"""Decky Trophy Toasts backend.

- Serves bundled / user-picked audio and the bundled display fonts to the frontend
  as data: URIs (CEF can't load raw filesystem paths), so nothing needs the network.
- Keeps small on-disk caches (achievement rarity + icons, a settings backup) so the
  toast is complete when the Deck is offline.
- Launches the over-game overlay helper.

Rarity (global unlock %) is fetched by the frontend — Python's urllib can't verify
the Steam API's TLS cert on-device, but CEF can — and cached here."""

import asyncio
import base64
import hashlib
import json
import os
import re
import signal
import time
import shutil
import subprocess

import decky

# Extension -> MIME type for the audio formats CEF can play via <audio>.
_MIME = {
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/opus",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".webm": "audio/webm",
}

# Refuse absurdly large files — notification sounds are short.
_MAX_BYTES = 8 * 1024 * 1024  # 8 MiB

_PLUGIN_DIR = os.environ.get("DECKY_PLUGIN_DIR") or os.path.dirname(os.path.abspath(__file__))
_SOUND_DIR = os.path.join(_PLUGIN_DIR, "assets", "sounds")

_BUILTIN_PREFIX = "builtin:"

# Bundled display fonts (SIL OFL, see assets/fonts/OFL.txt): served inline so the
# toast never needs Google Fonts (works offline, and nothing is requested online).
_FONT_DIR = os.path.join(_PLUGIN_DIR, "assets", "fonts")
_font_css_cache = {}

# On-disk caches / backup. Runtime dir = disposable caches; settings dir = user data.
_RUNTIME_DIR = os.environ.get("DECKY_PLUGIN_RUNTIME_DIR") or os.path.join(_PLUGIN_DIR, ".runtime")
_SETTINGS_DIR = os.environ.get("DECKY_PLUGIN_SETTINGS_DIR") or os.path.join(_PLUGIN_DIR, ".settings")
_RARITY_DIR = os.path.join(_RUNTIME_DIR, "rarity")
_ICON_DIR = os.path.join(_RUNTIME_DIR, "icons")
_SETTINGS_FILE = os.path.join(_SETTINGS_DIR, "settings.json")
_MAX_ICON_CHARS = 700 * 1024          # one icon as a data: URI
_MAX_ICON_CACHE_BYTES = 48 * 1024 * 1024
_MAX_JSON_CHARS = 2 * 1024 * 1024


def _write_atomic(path: str, text: str):
    """Write text via a temp file + rename so a crash never leaves a half file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(tmp, path)


def _icon_path(url: str) -> str:
    return os.path.join(_ICON_DIR, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".txt")


def _prune_icons():
    """Keep the icon cache under its size cap (oldest files go first)."""
    try:
        files = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(_ICON_DIR) if e.is_file()]
        total = sum(f[1] for f in files)
        if total <= _MAX_ICON_CACHE_BYTES:
            return
        for _mt, size, path in sorted(files):
            os.remove(path)
            total -= size
            if total <= _MAX_ICON_CACHE_BYTES * 0.8:
                break
    except Exception:  # pylint: disable=broad-except
        pass


def _build_font_css(font_id: str) -> str:
    """@font-face rules for a bundled font with the files inlined as data: URIs."""
    with open(os.path.join(_FONT_DIR, "fonts.json"), "r", encoding="utf-8") as file:
        manifest = json.load(file)
    font = manifest.get(font_id)
    if not font:
        return ""
    # One rule per file. A variable font is listed once per requested weight: merge
    # those into a weight RANGE. A single static weight is widened to 100..900 so the
    # card's 600/700/800 text still matches it (e.g. "Press Start 2P" is 400 only).
    by_file = {}
    for face in font["faces"]:
        entry = by_file.setdefault(face["file"], {"weights": [], "range": face["range"]})
        entry["weights"] += [int(w) for w in str(face["weight"]).split()]
    all_weights = {w for e in by_file.values() for w in e["weights"]}
    out = []
    for name, entry in by_file.items():
        if not re.fullmatch(r"[\w.-]+\.woff2", name):
            continue
        with open(os.path.join(_FONT_DIR, name), "rb") as file:
            b64 = base64.b64encode(file.read()).decode("ascii")
        lo, hi = min(entry["weights"]), max(entry["weights"])
        weight = "100 900" if len(all_weights) == 1 else (f"{lo} {hi}" if lo != hi else str(lo))
        out.append(
            "@font-face{font-family:'%s';font-style:normal;font-weight:%s;font-display:block;"
            "src:url(data:font/woff2;base64,%s) format('woff2');unicode-range:%s;}"
            % (font["family"], weight, b64, entry["range"])
        )
    return "".join(out)

# --- Over-game overlay ---------------------------------------------------------
# A separate GTK process (bin/overlay_helper.py) draws the toast card OVER the
# running game via gamescope's GAMESCOPE_EXTERNAL_OVERLAY (same layer as the FPS
# counter). A popup created inside Steam can't do this — it only shows with the
# Steam overlay open. See overlay_helper.py for the mechanism.
_HELPER = os.path.join(_PLUGIN_DIR, "assets", "overlay_helper.py")
_OVERLAY_PNG = os.path.join(os.environ.get("DECKY_PLUGIN_RUNTIME_DIR") or "/tmp", "overlay.png")
_MAX_PNG_BYTES = 6 * 1024 * 1024  # 6 MiB
# Stacked mode: card specs + sheets for the running helper (see stack_overlay).
_STACK_DIR = os.path.join(os.path.dirname(_OVERLAY_PNG), "stack")
# A busy system (a game loading, a mission ending) can keep the helper from starting or
# from reading a new card for seconds. It is waited for, never replaced while it is only
# slow: replacing it threw away the cards it had not shown yet.
_HELPER_START_S = 10.0   # from launch to its first frame
_HELPER_READ_S = 6.0     # for a running helper to take one more card


def _builtin_path(sound_id: str):
    """Resolve a bundled sound id to its file path (guards against traversal)."""
    if not sound_id or "/" in sound_id or "\\" in sound_id or ".." in sound_id:
        return None
    for ext in _MIME:
        path = os.path.join(_SOUND_DIR, sound_id + ext)
        if os.path.isfile(path):
            return path
    return None


def _to_data_uri(path: str):
    """Base64-encode an audio file into a data: URI result dict."""
    ext = os.path.splitext(path)[1].lower()
    mime = _MIME.get(ext)
    if not mime:
        return {"ok": False, "error": f"unsupported extension: {ext}"}

    size = os.path.getsize(path)
    if size > _MAX_BYTES:
        return {"ok": False, "error": f"file too large ({size} bytes)"}

    with open(path, "rb") as file:
        data = file.read()
    b64 = base64.b64encode(data).decode("ascii")
    return {"ok": True, "uri": f"data:{mime};base64,{b64}"}


class Plugin:
    """Decky plugin entry point."""

    _overlay_proc = None

    async def _main(self):
        self._overlay_proc = None
        decky.logger.info("Decky Trophy Toasts backend loaded")

    async def _unload(self):
        self._kill_overlay()
        decky.logger.info("Decky Trophy Toasts backend unloaded")

    async def _uninstall(self):
        decky.logger.info("Decky Trophy Toasts uninstalled")

    async def list_builtin_sounds(self):
        """List the sounds bundled with the plugin: [{id, name}, ...]."""
        try:
            if not os.path.isdir(_SOUND_DIR):
                return []
            out = []
            for entry in sorted(os.listdir(_SOUND_DIR)):
                base, ext = os.path.splitext(entry)
                if ext.lower() in _MIME:
                    out.append({"id": base, "name": base.replace("-", " ").replace("_", " ").title()})
            return out
        except Exception as err:  # pylint: disable=broad-except
            decky.logger.exception("list_builtin_sounds failed")
            return {"error": str(err)}

    async def read_sound_data_uri(self, source: str):
        """Return an audio source as a data: URI. `source` is an absolute path
        or "builtin:<id>" for a bundled sound."""
        try:
            if source and source.startswith(_BUILTIN_PREFIX):
                path = _builtin_path(source[len(_BUILTIN_PREFIX):])
                if not path:
                    return {"ok": False, "error": "built-in sound not found"}
            else:
                path = source
                if not path or not os.path.isfile(path):
                    return {"ok": False, "error": "file not found"}
            return _to_data_uri(path)
        except Exception as err:  # pylint: disable=broad-except
            decky.logger.exception("read_sound_data_uri failed")
            return {"ok": False, "error": str(err)}

    async def get_font_css(self, font_id: str):
        """Inline @font-face CSS for a bundled display font ('' if unknown)."""
        try:
            font_id = str(font_id or "")
            if font_id not in _font_css_cache:
                _font_css_cache[font_id] = _build_font_css(font_id)
            return {"ok": True, "css": _font_css_cache[font_id]}
        except Exception as err:  # pylint: disable=broad-except
            decky.logger.exception("get_font_css failed")
            return {"ok": False, "error": str(err)}

    # --- Offline caches -------------------------------------------------------
    async def rarity_put(self, appid, data: str):
        """Store an app's {achievement id: global %} map (JSON text)."""
        try:
            if not str(appid).isdigit() or len(data or "") > _MAX_JSON_CHARS:
                return {"ok": False}
            json.loads(data)
            _write_atomic(os.path.join(_RARITY_DIR, f"{int(appid)}.json"), data)
            return {"ok": True}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def rarity_get(self, appid):
        """Return the stored rarity map for an app (JSON text), if any."""
        try:
            path = os.path.join(_RARITY_DIR, f"{int(appid)}.json")
            if not os.path.isfile(path):
                return {"ok": False}
            with open(path, "r", encoding="utf-8") as file:
                return {"ok": True, "data": file.read()}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def icon_put(self, url: str, data_uri: str):
        """Cache one achievement icon (a data: URI) under its source URL."""
        try:
            if not url or not str(data_uri).startswith("data:image/") or len(data_uri) > _MAX_ICON_CHARS:
                return {"ok": False}
            _write_atomic(_icon_path(url), data_uri)
            return {"ok": True}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def icon_get(self, url: str):
        """Return a cached achievement icon as a data: URI, if present."""
        try:
            path = _icon_path(url or "")
            if not os.path.isfile(path):
                return {"ok": False}
            with open(path, "r", encoding="utf-8") as file:
                return {"ok": True, "uri": file.read()}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def icons_missing(self, urls):
        """Of the given icon URLs, return the ones not cached yet (and prune the cache)."""
        try:
            _prune_icons()
            return [u for u in (urls or []) if isinstance(u, str) and not os.path.isfile(_icon_path(u))]
        except Exception:  # pylint: disable=broad-except
            return []

    async def settings_save(self, data: str):
        """Back the settings JSON up on disk (localStorage is lost with Steam's cache)."""
        try:
            if len(data or "") > _MAX_JSON_CHARS:
                return {"ok": False}
            json.loads(data)
            _write_atomic(_SETTINGS_FILE, data)
            return {"ok": True}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def settings_load(self):
        """Return the settings backup (JSON text), if any."""
        try:
            if not os.path.isfile(_SETTINGS_FILE):
                return {"ok": False}
            with open(_SETTINGS_FILE, "r", encoding="utf-8") as file:
                return {"ok": True, "data": file.read()}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    # --- Over-game overlay ----------------------------------------------------
    def _launch_helper(self, args_list):
        """Launch the GTK overlay helper detached, as the `deck` user, on :0."""
        env_args = ["env", "DISPLAY=:0", "GDK_BACKEND=x11",
                    "XDG_RUNTIME_DIR=/run/user/1000", "python3", _HELPER] + args_list
        if os.geteuid() == 0 and shutil.which("runuser"):
            cmd = ["runuser", "-u", "deck", "--"] + env_args
        else:
            cmd = env_args
        return subprocess.Popen(  # pylint: disable=consider-using-with
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )

    def _new_receipt(self, name):
        """A file the helper removes once its first frame is drawn ("" = cannot tell)."""
        try:
            os.makedirs(_STACK_DIR, exist_ok=True)
            os.chmod(_STACK_DIR, 0o777)  # the helper (deck user) deletes what it reads
            path = os.path.join(_STACK_DIR, name + ".up")
            with open(path, "w", encoding="utf-8") as file:
                file.write("1")
            os.chmod(path, 0o666)
            return path
        except OSError:
            return ""

    async def _wait_gone(self, proc, path, seconds):
        """Wait for the helper to remove `path`: "done", "dead" (it exited first) or
        "slow" (still running, but the time is up)."""
        end = time.monotonic() + seconds
        while True:
            if not os.path.exists(path):
                return "done"
            if proc.poll() is not None:
                return "done" if not os.path.exists(path) else "dead"
            if time.monotonic() >= end:
                return "slow"
            await asyncio.sleep(0.03)

    async def _wait_up(self, proc, receipt):
        """After a launch: wait for the first frame. Returns the launch's result; "up"
        = the card is on screen now, so its sound and its time start now."""
        if not receipt:
            return {"ok": True, "launched": True, "up": False}
        state = await self._wait_gone(proc, receipt, _HELPER_START_S)
        try:
            os.remove(receipt)
        except OSError:
            pass
        if state == "dead":
            return {"ok": False, "error": "overlay helper exited before showing the card"}
        if state == "slow":
            decky.logger.warning("overlay helper: no first frame after %.0f s", _HELPER_START_S)
        return {"ok": True, "launched": True, "up": state == "done"}

    def _kill_overlay(self):
        """Stop a running overlay helper (and any stray ones)."""
        proc = getattr(self, "_overlay_proc", None)
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # pylint: disable=broad-except
                pass
        self._overlay_proc = None
        try:
            subprocess.run(["pkill", "-f", _HELPER], check=False, timeout=3)
        except Exception:  # pylint: disable=broad-except
            pass

    async def show_overlay(self, png_b64, anchor="top-center", margin=28,
                           w=0, h=0, dur_ms=5000, anim="slide", auto_scale=True,
                           offset_x=0, offset_y=0):
        """Render the toast card OVER the running game. `png_b64` is the card as a
        base64 PNG (data: URI prefix allowed). w/h are the card's display size on a
        1280x800 screen; with `auto_scale` the helper scales them by the real output
        resolution (dock / TV). The helper positions the card by `anchor`."""
        try:
            if not os.path.isfile(_HELPER):
                return {"ok": False, "error": "overlay helper missing"}
            data = png_b64 or ""
            if data.strip().startswith("data:") and "," in data[:64]:
                data = data.split(",", 1)[1]
            raw = base64.b64decode(data, validate=False)
            if not raw:
                return {"ok": False, "error": "empty png"}
            if len(raw) > _MAX_PNG_BYTES:
                return {"ok": False, "error": f"png too large ({len(raw)} bytes)"}
            os.makedirs(os.path.dirname(_OVERLAY_PNG), exist_ok=True)
            with open(_OVERLAY_PNG, "wb") as file:
                file.write(raw)
            os.chmod(_OVERLAY_PNG, 0o644)  # readable by the deck user
            self._kill_overlay()
            anchors = ("top-left", "top-center", "top-right",
                       "bottom-left", "bottom-center", "bottom-right", "center")
            anchor = anchor if anchor in anchors else "top-center"
            anim = anim if anim in ("slide", "fade", "none") else "slide"
            args_list = [
                "--png", _OVERLAY_PNG,
                "--anchor", anchor, "--margin", str(int(margin)),
                "--w", str(int(w)), "--h", str(int(h)),
                "--dur-ms", str(int(dur_ms)), "--anim", anim,
                "--auto-scale", "1" if auto_scale else "0",
                "--offset-x", str(int(offset_x or 0)), "--offset-y", str(int(offset_y or 0)),
            ]
            receipt = self._new_receipt("single")
            if receipt:
                args_list += ["--receipt", receipt]
            proc = self._launch_helper(args_list)
            self._overlay_proc = proc
            self._overlay_stack = False
            return await self._wait_up(proc, receipt)
        except Exception as err:  # pylint: disable=broad-except
            decky.logger.exception("show_overlay failed")
            return {"ok": False, "error": str(err)}

    def _decode_png(self, png_b64):
        data = png_b64 or ""
        if data.strip().startswith("data:") and "," in data[:64]:
            data = data.split(",", 1)[1]
        raw = base64.b64decode(data, validate=False)
        if not raw:
            raise ValueError("empty png")
        if len(raw) > _MAX_PNG_BYTES:
            raise ValueError(f"png too large ({len(raw)} bytes)")
        return raw

    async def stack_overlay(self, card_id, png_b64, anchor="top-center", margin=28,
                            w=0, h=0, dur_ms=5000, anim="slide", auto_scale=True,
                            offset_x=0, offset_y=0, stack_dir="auto"):
        """Stacked mode: show this card together with the ones already on screen.

        One helper keeps running and picks up every card dropped into _STACK_DIR (a
        spec file it deletes once read). If no helper is running, or the one running
        leaves (or hangs) without picking the card up, a new one starts.
        Returns once the card is up: {"ok", "launched", "up"}; launched = a new helper
        had to start, up = its first frame has been drawn."""
        try:
            if not os.path.isfile(_HELPER):
                return {"ok": False, "error": "overlay helper missing"}
            raw = self._decode_png(png_b64)
            cid = re.sub(r"[^A-Za-z0-9_-]", "", str(card_id))[:40] or str(int(time.time() * 1000))
            os.makedirs(_STACK_DIR, exist_ok=True)
            os.chmod(_STACK_DIR, 0o777)  # the helper (deck user) deletes what it reads
            png_path = os.path.join(_STACK_DIR, cid + ".png")
            with open(png_path, "wb") as file:
                file.write(raw)
            os.chmod(png_path, 0o666)
            anchors = ("top-left", "top-center", "top-right",
                       "bottom-left", "bottom-center", "bottom-right", "center")
            spec = {
                "id": cid, "png": png_path,
                "anchor": anchor if anchor in anchors else "top-center",
                "margin": int(margin), "w": int(w), "h": int(h), "dur_ms": int(dur_ms),
                "anim": anim if anim in ("slide", "fade", "none") else "slide",
                "auto_scale": bool(auto_scale),
                "offset_x": int(offset_x or 0), "offset_y": int(offset_y or 0),
                "stack_dir": stack_dir if stack_dir in ("auto", "down", "up") else "auto",
            }
            spec_path = os.path.join(_STACK_DIR, cid + ".json")
            _write_atomic(spec_path, json.dumps(spec))
            os.chmod(spec_path, 0o666)

            proc = getattr(self, "_overlay_proc", None)
            if getattr(self, "_overlay_stack", False) and proc is not None and proc.poll() is None:
                state = await self._wait_gone(proc, spec_path, _HELPER_READ_S)
                if state == "done":
                    return {"ok": True, "launched": False, "up": True}
                if state == "slow":
                    decky.logger.warning("overlay helper hung: starting a new one")
            # Start a fresh stack helper; it takes every spec in the folder, this one too.
            self._kill_overlay()
            for name in os.listdir(_STACK_DIR):       # leftovers of an earlier run
                if not name.startswith(cid + "."):
                    try:
                        os.remove(os.path.join(_STACK_DIR, name))
                    except OSError:
                        pass
            args_list = ["--stack", _STACK_DIR, "--anchor", spec["anchor"], "--margin", str(int(margin))]
            receipt = self._new_receipt(cid)
            if receipt:
                args_list += ["--receipt", receipt]
            proc = self._launch_helper(args_list)
            self._overlay_proc = proc
            self._overlay_stack = True
            res = await self._wait_up(proc, receipt)
            if not res["ok"]:
                for path in (spec_path, png_path):    # shown another way: not again later
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            return res
        except Exception as err:  # pylint: disable=broad-except
            decky.logger.exception("stack_overlay failed")
            return {"ok": False, "error": str(err)}

    async def dismiss_stack(self, card_id):
        """Stacked mode: play this card's exit animation now (more unlocks waiting)."""
        try:
            cid = re.sub(r"[^A-Za-z0-9_-]", "", str(card_id))[:40]
            if not cid or not os.path.isdir(_STACK_DIR):
                return {"ok": False}
            path = os.path.join(_STACK_DIR, cid + ".dismiss")
            _write_atomic(path, "1")
            os.chmod(path, 0o666)
            return {"ok": True}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def dismiss_overlay(self):
        """Ask the current overlay to play its exit animation now (more toasts queued)."""
        try:
            proc = getattr(self, "_overlay_proc", None)
            if proc is not None and proc.poll() is None:
                proc.send_signal(signal.SIGUSR1)
                return {"ok": True}
            return {"ok": False}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def overlay_alive(self):
        """Whether the helper launched by the last show_overlay is still running. A
        helper that died right after launch means the toast never showed."""
        proc = getattr(self, "_overlay_proc", None)
        return {"alive": proc is not None and proc.poll() is None}

    async def overlay_check(self):
        """One-off self test: can the overlay helper run here at all (python3 with
        GTK 3 + cairo, an X display)? The frontend only hides Steam's own achievement
        toast while this holds, so an unlock is never left with no notification."""
        try:
            if not os.path.isfile(_HELPER):
                return {"ok": False, "error": "helper missing"}
            code = ("import cairo, gi; gi.require_version('Gtk', '3.0'); "
                    "from gi.repository import Gtk, Gdk, GdkPixbuf; "
                    "import sys; sys.exit(0 if Gtk.init_check(None)[0] else 3)")
            env = dict(os.environ, DISPLAY=":0", GDK_BACKEND="x11", XDG_RUNTIME_DIR="/run/user/1000")
            cmd = ["python3", "-W", "ignore", "-c", code]
            if os.geteuid() == 0 and shutil.which("runuser"):
                cmd = ["runuser", "-u", "deck", "--", "env", "DISPLAY=:0", "GDK_BACKEND=x11",
                       "XDG_RUNTIME_DIR=/run/user/1000"] + cmd
            res = subprocess.run(cmd, env=env, check=False, timeout=12,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if res.returncode == 0:
                return {"ok": True}
            return {"ok": False, "error": (res.stderr or b"").decode("utf-8", "replace")[-300:]
                    or f"exit {res.returncode}"}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def display_info(self):
        """The output resolution the overlay is drawn on ({w, h}; 1280x800 on a Deck)."""
        try:
            env = dict(os.environ, DISPLAY=":0")
            res = subprocess.run(["xdpyinfo"], env=env, check=False, timeout=4,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            found = re.search(r"dimensions:\s+(\d+)x(\d+)", (res.stdout or b"").decode("utf-8", "replace"))
            if found:
                return {"ok": True, "w": int(found.group(1)), "h": int(found.group(2))}
        except Exception:  # pylint: disable=broad-except
            pass
        return {"ok": False, "w": 1280, "h": 800}

    # --- Preset export / import ---------------------------------------------------
    async def export_presets(self, folder: str, data: str):
        """Write the presets JSON into `folder`; returns the file path."""
        try:
            if not folder or not os.path.isdir(folder) or len(data or "") > _MAX_JSON_CHARS:
                return {"ok": False, "error": "invalid folder"}
            json.loads(data)
            path = os.path.join(folder, time.strftime("trophy-toasts-presets-%Y%m%d-%H%M%S.json"))
            _write_atomic(path, data)
            return {"ok": True, "path": path}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def import_presets(self, path: str):
        """Read a presets JSON file chosen by the user; returns its text."""
        try:
            if not path or not path.lower().endswith(".json") or not os.path.isfile(path):
                return {"ok": False, "error": "not a .json file"}
            if os.path.getsize(path) > _MAX_JSON_CHARS:
                return {"ok": False, "error": "file too large"}
            with open(path, "r", encoding="utf-8") as file:
                text = file.read()
            json.loads(text)
            return {"ok": True, "data": text}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}

    async def hide_overlay(self):
        """Stop the current over-game overlay immediately."""
        try:
            self._kill_overlay()
            return {"ok": True}
        except Exception as err:  # pylint: disable=broad-except
            return {"ok": False, "error": str(err)}
