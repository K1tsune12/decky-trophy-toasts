#!/usr/bin/env python3
"""Companion overlay for Decky Trophy Toasts.

Shows a pre-rendered toast card (a transparent PNG) OVER the running game on
gamescope (Steam Deck / handhelds). A plugin popup created inside Steam is
nested in the Steam surface and only shows when the Steam overlay is open; a
*separate process* with its own top-level X window that marks itself
GAMESCOPE_EXTERNAL_OVERLAY=1 (the same mechanism mangoapp/the FPS counter uses)
is composited above the game continuously.

Key points (all validated on-device):
  * gamescope draws the external overlay from (0,0), ignoring window position, so
    the window is full-screen & transparent and the card is painted at an offset.
  * a static window is dropped after ~1-2s; we must keep presenting frames, so we
    queue a redraw on a timer (GTK add_tick_callback does NOT work here).
  * an empty input region makes the window click-through so game input is intact.

Usage:
  overlay_helper.py --png PATH --w W --h H --dur-ms MS [--anchor A] [--margin M]
                    [--screen-w SW] [--screen-h SH] [--anim slide|fade|none]
  overlay_helper.py --stack DIR ...   (several cards at once, see main())
"""
import argparse
import json
import math
import os
import signal
import subprocess
import sys
import time
import traceback
import types

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, Gtk, GdkPixbuf, GdkX11, GLib  # noqa: E402

_LOG = "/tmp/ktt_helper.log"
# Effect-config flags encoded in the PNG's extra bottom rows (see overlay.ts).
# Order/geometry MUST match encodeFlags() in overlay.ts.
FLAG_ROWS = 4
FLAG_BLOCK = 6
FX_IDS = ["border", "glowline", "edgepulse", "edgerainbow",
          "sparkles", "stars", "confetti",
          "accentbar", "comet", "stamp", "glint", "shockwave", "flash", "blooddrip",
          "bloodrain",
          "waterdrip", "waterrain"]
AMB_IDS = ["flow", "hue", "pulse", "flow-pulse", "breathe"]
# Entrance animations, same order as ANIMATIONS in themes.ts / ANIM_IDS in overlay.ts.
ANIM_IDS = ["slide-down", "slide-up", "slide-left", "slide-right",
            "fade", "pop", "bounce", "flip", "glow-in"]


def read_flags(pixbuf, h):
    """Decode the enabled effects + ambient + corner radius from the flag rows."""
    try:
        nch = pixbuf.get_n_channels()
        rowstride = pixbuf.get_rowstride()
        px = pixbuf.get_pixels()
        y = h - 2

        def on(block):
            idx = y * rowstride + (block * FLAG_BLOCK + FLAG_BLOCK // 2) * nch
            return px[idx] > 128

        if not on(0):  # magic marker
            return {}
        fx = {fid for j, fid in enumerate(FX_IDS) if on(1 + j)}
        base = 1 + len(FX_IDS)
        ambient = ""
        for j, aid in enumerate(AMB_IDS):
            if on(base + j):
                ambient = aid

        def num(block):
            return px[y * rowstride + (block * FLAG_BLOCK + FLAG_BLOCK // 2) * nch]

        rblock = base + len(AMB_IDS)                  # 19: radius
        radius = num(rblock)
        icon = (num(rblock + 1), num(rblock + 2), num(rblock + 3))  # 20,21,22: x,y,size
        ai = num(rblock + 4)                          # 23: entrance anim index
        anim = ANIM_IDS[ai] if ai < len(ANIM_IDS) else "slide-down"
        acc = (num(rblock + 5), num(rblock + 6), num(rblock + 7))  # 24,25,26: accent A
        fxc = (num(rblock + 8), num(rblock + 9), num(rblock + 10))  # 27,28,29: fx color
        accb = (num(rblock + 11), num(rblock + 12), num(rblock + 13))  # 30,31,32: accent B
        copac = num(rblock + 14)                       # 33: whole-card opacity (0..100)
        glow = (num(rblock + 15), num(rblock + 16), num(rblock + 17))  # 34..36: theme glow
        glowa = num(rblock + 18)                       # 37: glow alpha (0..100)
        acctop = num(rblock + 19) > 0                  # 38: accent bar on top (centered)
        rare = num(rblock + 20) > 0                    # 39: rare tier (shimmer + glow pulse)
        layers = num(rblock + 21) > 0                  # 40: sheet = card / card-no-icon / icon
        rs = num(rblock + 22)                          # 41: render scale (sheet px per CSS px)
        glass = num(rblock + 23) > 0                   # 42: glass (blur the game behind the card)
        return {"magic": True, "glass": glass, "fx": fx, "ambient": ambient, "radius": radius,
                "icon": icon, "anim": anim, "accent": acc, "fxcolor": fxc,
                "accentb": accb, "cardopacity": copac, "glow": glow, "glowa": glowa,
                "acctop": acctop, "rare": rare, "layers": layers, "rs": rs}
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        return {}


def log(msg):
    """Append a diagnostic line (helper stderr is discarded by the backend)."""
    try:
        with open(_LOG, "a", encoding="utf-8") as fh:
            fh.write("%.2f %s\n" % (time.time(), msg))
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        pass


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--png", default="", help="the card sheet (optional with --stack)")
    p.add_argument("--w", type=int, default=0, help="draw width (0 = PNG width)")
    p.add_argument("--h", type=int, default=0, help="draw height (0 = PNG height)")
    p.add_argument("--dur-ms", type=int, default=5000)
    p.add_argument("--screen-w", type=int, default=0)
    p.add_argument("--screen-h", type=int, default=0)
    p.add_argument("--anchor", default="top-center",
                   choices=["top-left", "top-center", "top-right",
                            "bottom-left", "bottom-center", "bottom-right",
                            "center"])
    p.add_argument("--margin", type=int, default=28)
    p.add_argument("--offset-x", type=int, default=0,
                   help="nudge from the anchor, px on a 1280x800 screen (+ = right)")
    p.add_argument("--offset-y", type=int, default=0,
                   help="nudge from the anchor, px on a 1280x800 screen (+ = down)")
    p.add_argument("--anim", default="slide", choices=["slide", "fade", "none"])
    p.add_argument("--auto-scale", type=int, default=0,
                   help="1 = scale the card by the real screen size (w/h/margin are for 1280x800)")
    p.add_argument("--mirror", type=int, default=1,
                   help="1 = keep the displaced external overlay (FPS counter) visible under the toast")
    p.add_argument("--mirror-test", default="",
                   help="test harness: xid (hex) of a window to mirror; writes its used region to "
                        "--dump-dir as mirror.png and exits without showing anything")
    p.add_argument("--stack", default="",
                   help="live stack: keep running and also show the cards (<id>.json specs) the "
                        "backend drops into this folder, one below the other")
    p.add_argument("--dump-dir", default="", help="test harness: write frames here and exit")
    p.add_argument("--dump-times", default="", help="comma-separated ms for --dump-dir")
    return p.parse_args()


def anchor_xy(anchor, margin, sw, sh, cw, ch):
    """Compute the card's top-left (x, y) for an anchor within the screen."""
    if anchor.endswith("left"):
        x = margin
    elif anchor.endswith("right"):
        x = sw - cw - margin
    else:
        x = (sw - cw) // 2
    if anchor.startswith("bottom"):
        y = sh - ch - margin
    elif anchor == "center":
        y = (sh - ch) // 2
    else:  # top-*
        y = margin + 12  # clear the status strip
    return x, y


def rr_perimeter(x, y, w, h, r, step=3.0):
    """Densely sample a rounded-rect outline (clockwise) -> [(px,py,cumlen)], total.
    Used to draw the glowline's travelling segment as an explicit polyline that
    wraps smoothly across the start/end seam (cairo dashing on a closed path does
    not, which made the segment jump at the corner)."""
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    raw = []

    def line(x0, y0, x1, y1):
        d = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(d / step))
        for i in range(n + 1):
            t = i / n
            raw.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))

    def arc(cx, cy, a0, a1):
        al = abs(a1 - a0) * r
        n = max(1, int(al / step))
        for i in range(n + 1):
            a = a0 + (a1 - a0) * i / n
            raw.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    line(x + r, y, x + w - r, y)                       # top edge
    arc(x + w - r, y + r, -math.pi / 2, 0)             # top-right
    line(x + w, y + r, x + w, y + h - r)               # right edge
    arc(x + w - r, y + h - r, 0, math.pi / 2)          # bottom-right
    line(x + w - r, y + h, x + r, y + h)               # bottom edge
    arc(x + r, y + h - r, math.pi / 2, math.pi)        # bottom-left
    line(x, y + h - r, x, y + r)                        # left edge
    arc(x + r, y + r, math.pi, 1.5 * math.pi)          # top-left

    pts = []
    for (px, py) in raw:
        if pts:
            lx, ly, ll = pts[-1]
            d = math.hypot(px - lx, py - ly)
            if d < 0.01:
                continue
            pts.append((px, py, ll + d))
        else:
            pts.append((px, py, 0.0))
    total = pts[-1][2] if pts else 0.0
    return pts, total


def poly_path(cr, pts):
    """Trace a polyline (list of (x,y[,...])) as the current cairo path."""
    first = True
    for p in pts:
        if first:
            cr.move_to(p[0], p[1])
            first = False
        else:
            cr.line_to(p[0], p[1])


def window_poly(pts, total, a, seg):
    """Points of the perimeter within arc-length [a, a+seg], wrapping the seam."""
    b = a + seg
    out = []
    for (px, py, cl) in pts:
        if a <= cl <= b:
            out.append((cl, px, py))
        c2 = cl + total
        if a <= c2 <= b:
            out.append((c2, px, py))
    out.sort()
    return [(p[1], p[2]) for p in out]


def sample_accent(pixbuf):
    """Pick the accent color from the card's left-edge accent bar; fallback gold."""
    gold = (1.0, 0.81, 0.42)
    try:
        w = pixbuf.get_width()
        h = pixbuf.get_height()
        nch = pixbuf.get_n_channels()
        rowstride = pixbuf.get_rowstride()
        px = pixbuf.get_pixels()
        x = max(1, int(w * 0.012))
        for frac in (0.4, 0.5, 0.6, 0.3):
            y = int(h * frac)
            idx = y * rowstride + x * nch
            r, g, b = px[idx], px[idx + 1], px[idx + 2]
            a = px[idx + 3] if nch == 4 else 255
            if a > 170 and (r + g + b) > 130:
                return (r / 255.0, g / 255.0, b / 255.0)
        return gold
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        return gold


# While gamescope's conditional blur is on (GAMESCOPE_BLUR_MODE 1: Steam menus, or a
# plugin such as Midnight Glass Overlay), it blurs the game behind every overlay pixel
# whose opacity is above 5%. A soft glow fades through that threshold, so the blur
# would also show around the card, with an edge that moves as the glow pulses. Its
# layers are premultiplied, so a pixel with colour and zero opacity is pure light added
# on top of the game: drawn that way, glows still shine but never trigger the blur, and
# only the card itself (opaque enough) gets the frosted background.
LIGHT = {"on": False}


def light_copy(surf):
    """The same pixels with opacity zero (premultiplied colour kept): pure light."""
    surf.flush()
    w, h, stride = surf.get_width(), surf.get_height(), surf.get_stride()
    buf = bytearray(bytes(surf.get_data()))
    buf[3::4] = bytes(len(buf) // 4)                  # ARGB32 little-endian: B, G, R, A
    out = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, w, h, stride)
    return out, buf                                   # keep the buffer alive with it


class BlurWatch:
    """Reads gamescope's blur mode from the root window (one X connection, reused)."""

    def __init__(self):
        import ctypes  # pylint: disable=import-outside-toplevel
        self.ct = ctypes
        self.x11 = None
        self.dpy = None
        try:
            x11 = ctypes.CDLL("libX11.so.6")
            vp, ul = ctypes.c_void_p, ctypes.c_ulong
            x11.XOpenDisplay.restype = vp
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XDefaultRootWindow.restype = ul
            x11.XDefaultRootWindow.argtypes = [vp]
            x11.XInternAtom.restype = ul
            x11.XInternAtom.argtypes = [vp, ctypes.c_char_p, ctypes.c_int]
            x11.XGetWindowProperty.argtypes = [
                vp, ul, ul, ctypes.c_long, ctypes.c_long, ctypes.c_int, ul,
                ctypes.POINTER(ul), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ul),
                ctypes.POINTER(ul), ctypes.POINTER(ctypes.POINTER(ul))]
            x11.XFree.argtypes = [vp]
            self.dpy = x11.XOpenDisplay(None)
            if self.dpy:
                self.x11 = x11
                self.root = x11.XDefaultRootWindow(self.dpy)
                self.atom = x11.XInternAtom(self.dpy, b"GAMESCOPE_BLUR_MODE", 0)
        except Exception as err:  # noqa: BLE001  pylint: disable=broad-except
            log("blur watch unavailable: " + str(err))
            self.x11 = None

    def mode(self):
        if self.x11 is None:
            return 0
        ct, ul = self.ct, self.ct.c_ulong
        kind, fmt, count, after = ul(), ct.c_int(), ul(), ul()
        data = ct.POINTER(ul)()
        try:
            status = self.x11.XGetWindowProperty(self.dpy, self.root, self.atom, 0, 1, 0, 0,
                                                 ct.byref(kind), ct.byref(fmt), ct.byref(count),
                                                 ct.byref(after), ct.byref(data))
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            return 0
        value = 0
        if status == 0 and data:
            if count.value >= 1 and fmt.value == 32:
                value = int(data[0]) & 0xFFFFFFFF
            self.x11.XFree(data)
        return value


def set_overlay_atom(xid):
    """Mark the window as a gamescope external overlay (composited over the game)."""
    try:
        subprocess.run(
            ["xprop", "-id", hex(xid), "-f", "GAMESCOPE_EXTERNAL_OVERLAY", "32c",
             "-set", "GAMESCOPE_EXTERNAL_OVERLAY", "1"],
            check=False, timeout=5,
        )
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        pass


class GameBlur:
    """Frosted glass over the running game.

    A window over the game cannot see the game's pixels, but gamescope can blur them:
    with GAMESCOPE_BLUR_MODE = 1 (conditional) on the root window it blurs the game
    behind every non-transparent pixel of the layers above it. That is what Steam
    sets while its own menu is open (and why the card only looked frosted then).
    We set it while a glass card is on screen and put it back afterwards, unless
    someone else (Steam's menu) changed it in the meantime."""

    MODE = "GAMESCOPE_BLUR_MODE"

    def __init__(self):
        self.mine = False
        self.checked = -10.0

    def _get(self):
        try:
            out = subprocess.run(["xprop", "-root", self.MODE], capture_output=True,
                                 text=True, timeout=3).stdout
            return int(out.rsplit("=", 1)[1].strip().split(",")[0]) if "=" in out else 0
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            return None

    def _set(self, value):
        try:
            subprocess.run(["xprop", "-root", "-f", self.MODE, "32c", "-set", self.MODE, str(value)],
                           check=False, timeout=3)
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            pass

    def want(self, on):
        if on and not self.mine:
            # Steam's menu may already be blurring: look again at most once a second
            # (never spawn xprop every frame).
            now = time.monotonic()
            if now - self.checked < 1.0:
                return
            self.checked = now
            cur = self._get()
            if cur == 0:                              # Steam's menu blurring already: leave it
                self._set(1)
                self.mine = True
                log("blur: on")
        elif not on and self.mine:
            self.mine = False
            if self._get() == 1:
                self._set(0)
            log("blur: off")


class OverlayMirror:
    """Keeps the other external overlay visible while the toast is up.

    gamescope composites only ONE window carrying GAMESCOPE_EXTERNAL_OVERLAY at a time
    (the most opaque one; the topmost on a tie). While the toast is on screen that is
    our window, so the overlay it displaced — the Steam performance / FPS overlay
    (mangoapp), or another plugin's overlay — would vanish for the whole toast. This
    reads that window's pixels and paints them beneath the card, so nothing disappears.
    Only the region the other overlay actually draws in is refreshed."""

    PAD = 6

    def __init__(self, own_xid, force_xid=0):
        self.gwin = None
        self.geom = (0, 0, 0, 0)        # x, y, w, h of the mirrored window
        self.alpha = 1.0
        self.bbox = None                # used region inside it (x, y, w, h)
        self.surface = None             # that region's pixels (cairo surface)
        self.xid = 0
        try:
            found = self._find(own_xid, force_xid)
            if found:
                self.xid, self.geom, self.alpha = found
                self.gwin = GdkX11.X11Window.foreign_new_for_display(Gdk.Display.get_default(), self.xid)
        except Exception as err:  # noqa: BLE001  pylint: disable=broad-except
            log("mirror: discovery failed: " + str(err))
            self.gwin = None

    @staticmethod
    def _find(own_xid, force_xid):
        """The window gamescope would composite if ours were not there:
        (xid, (x, y, w, h), opacity 0..1) or None."""
        import ctypes  # pylint: disable=import-outside-toplevel

        class Attrs(ctypes.Structure):  # XWindowAttributes
            _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int),
                        ("height", ctypes.c_int), ("border_width", ctypes.c_int),
                        ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                        ("root", ctypes.c_ulong), ("cls", ctypes.c_int),
                        ("bit_gravity", ctypes.c_int), ("win_gravity", ctypes.c_int),
                        ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                        ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int),
                        ("colormap", ctypes.c_ulong), ("map_installed", ctypes.c_int),
                        ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                        ("your_event_mask", ctypes.c_long),
                        ("do_not_propagate_mask", ctypes.c_long),
                        ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]

        x11 = ctypes.CDLL("libX11.so.6")
        vp, ul = ctypes.c_void_p, ctypes.c_ulong
        x11.XOpenDisplay.restype = vp
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultRootWindow.restype = ul
        x11.XDefaultRootWindow.argtypes = [vp]
        x11.XInternAtom.restype = ul
        x11.XInternAtom.argtypes = [vp, ctypes.c_char_p, ctypes.c_int]
        x11.XQueryTree.argtypes = [vp, ul, ctypes.POINTER(ul), ctypes.POINTER(ul),
                                   ctypes.POINTER(ctypes.POINTER(ul)), ctypes.POINTER(ctypes.c_uint)]
        x11.XGetWindowProperty.argtypes = [
            vp, ul, ul, ctypes.c_long, ctypes.c_long, ctypes.c_int, ul,
            ctypes.POINTER(ul), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ul),
            ctypes.POINTER(ul), ctypes.POINTER(ctypes.POINTER(ul))]
        x11.XGetWindowAttributes.argtypes = [vp, ul, ctypes.POINTER(Attrs)]
        x11.XFree.argtypes = [vp]
        x11.XSync.argtypes = [vp, ctypes.c_int]
        x11.XCloseDisplay.argtypes = [vp]
        x11.XSetErrorHandler.restype = vp
        x11.XSetErrorHandler.argtypes = [vp]

        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return None
        # A window can go away mid-query; Xlib's default handler would kill us for that.
        handler = ctypes.CFUNCTYPE(ctypes.c_int, vp, vp)(lambda _d, _e: 0)
        previous = x11.XSetErrorHandler(ctypes.cast(handler, vp))
        best = None
        try:
            overlay_atom = x11.XInternAtom(dpy, b"GAMESCOPE_EXTERNAL_OVERLAY", 1)
            opacity_atom = x11.XInternAtom(dpy, b"_NET_WM_WINDOW_OPACITY", 1)

            def cardinal(window, atom, default):
                if not atom:
                    return default
                kind, fmt, count, after = ul(), ctypes.c_int(), ul(), ul()
                data = ctypes.POINTER(ul)()
                status = x11.XGetWindowProperty(dpy, window, atom, 0, 1, 0, 0,
                                                ctypes.byref(kind), ctypes.byref(fmt),
                                                ctypes.byref(count), ctypes.byref(after),
                                                ctypes.byref(data))
                value = default
                if status == 0 and data:
                    if count.value >= 1 and fmt.value == 32:
                        value = int(data[0]) & 0xFFFFFFFF
                    x11.XFree(data)
                return value

            root, parent, count = ul(), ul(), ctypes.c_uint()
            children = ctypes.POINTER(ul)()
            if overlay_atom and x11.XQueryTree(dpy, x11.XDefaultRootWindow(dpy), ctypes.byref(root),
                                               ctypes.byref(parent), ctypes.byref(children),
                                               ctypes.byref(count)):
                windows = [int(children[i]) for i in range(count.value)]   # bottom -> top
                if children:
                    x11.XFree(children)
                for window in windows:
                    if window == own_xid or (force_xid and window != force_xid):
                        continue
                    if not force_xid and not cardinal(window, overlay_atom, 0):
                        continue
                    attrs = Attrs()
                    if not x11.XGetWindowAttributes(dpy, window, ctypes.byref(attrs)):
                        continue
                    if attrs.map_state != 2 or attrs.width < 2 or attrs.height < 2:   # IsViewable
                        continue
                    opacity = cardinal(window, opacity_atom, 0xFFFFFFFF)
                    if opacity <= 0:
                        continue
                    # most opaque wins, the topmost on a tie (later in the list = higher)
                    if best is None or opacity >= best[2]:
                        best = (window, (attrs.x, attrs.y, attrs.width, attrs.height), opacity)
            x11.XSync(dpy, 0)
        finally:
            x11.XSetErrorHandler(previous)
            x11.XCloseDisplay(dpy)
        if not best:
            return None
        return best[0], best[1], best[2] / float(0xFFFFFFFF)

    def _grab(self, x, y, w, h):
        Gdk.error_trap_push()
        try:
            pixbuf = Gdk.pixbuf_get_from_window(self.gwin, x, y, w, h)
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            pixbuf = None
        finally:
            Gdk.error_trap_pop_ignored()
        return pixbuf

    @staticmethod
    def _used_box(pixbuf):
        """Bounding box of the non-transparent pixels, or None."""
        if pixbuf is None or not pixbuf.get_has_alpha():
            return None
        width, height = pixbuf.get_width(), pixbuf.get_height()
        stride, pixels = pixbuf.get_rowstride(), pixbuf.get_pixels()
        if stride == width * 4 and not pixels[3::4].strip(b"\0"):   # fully transparent
            return None
        top = bottom = None
        left, right = width, -1
        for row in range(height):
            start = row * stride
            alpha = pixels[start + 3:start + width * 4:4]
            lead = len(alpha) - len(alpha.lstrip(b"\0"))
            if lead == len(alpha):
                continue
            if top is None:
                top = row
            bottom = row
            left = min(left, lead)
            right = max(right, len(alpha.rstrip(b"\0")) - 1)
        if top is None:
            return None
        return left, top, right - left + 1, bottom - top + 1

    def refresh(self, full):
        """Re-read the mirrored overlay. `full` re-finds the region it draws in;
        otherwise only that region is read. Returns the window-space rectangle to
        repaint (x, y, w, h), or None when nothing changed on screen."""
        if self.gwin is None:
            return None
        _, _, width, height = self.geom
        old = self.bbox
        if not full and self.bbox is None:            # nothing drawn there: wait for the next full pass
            return None
        if full:
            whole = self._grab(0, 0, width, height)
            box = self._used_box(whole)
            if box is None:
                self.bbox, self.surface = None, None
            else:
                bx, by = max(0, box[0] - self.PAD), max(0, box[1] - self.PAD)
                bw = min(width - bx, box[2] + box[0] - bx + self.PAD)
                bh = min(height - by, box[3] + box[1] - by + self.PAD)
                self.bbox = (bx, by, bw, bh)
                self.surface = Gdk.cairo_surface_create_from_pixbuf(
                    whole.new_subpixbuf(bx, by, bw, bh), 1, None)
        else:
            part = self._grab(*self.bbox)
            if part is not None:
                self.surface = Gdk.cairo_surface_create_from_pixbuf(part, 1, None)
        boxes = [b for b in (old, self.bbox) if b]
        if not boxes:
            return None
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        return self.geom[0] + x0, self.geom[1] + y0, x1 - x0, y1 - y0

    def paint(self, cr):
        if self.surface is None or self.bbox is None:
            return
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.set_source_surface(self.surface, self.geom[0] + self.bbox[0], self.geom[1] + self.bbox[1])
        cr.paint_with_alpha(self.alpha)


def load_card(a, screen_w, screen_h):
    """Decode one card sheet and build its CSS-faithful animation engine.

    `a` carries png, w, h, dur_ms, anim, auto_scale and margin (the helper's
    command line, or one spec of a live stack). Returns the card's display size and
    render_at(cr, el, ox, oy), which draws it at time el (ms since it appeared)."""
    try:
        sheet = GdkPixbuf.Pixbuf.new_from_file(a.png)
    except Exception as err:  # noqa: BLE001  pylint: disable=broad-except
        log("cannot load png: " + str(err))
        raise

    # The PNG is the static card plus a few flag rows at the bottom that carry the
    # effect config (which effects to animate). Crop those off and decode them.
    sheet_w = sheet.get_width()
    sheet_h = sheet.get_height()
    flags = read_flags(sheet, sheet_h)
    if not flags:
        flags = {"fx": {"glint", "comet"}, "ambient": "", "radius": 0, "anim": "slide-down"}
    # With the icon "pop" on, the sheet stacks three renders of the card: the full
    # card, the card WITHOUT its icon, and the icon alone on transparent — so the
    # icon can really grow in from 0.4x like the CSS does (not just bump).
    has_layers = bool(flags.get("layers", False))
    card_src_h = max(1, (sheet_h - FLAG_ROWS) // (3 if has_layers else 1))

    # Real output size. w/h/margin arrive sized for the Deck's 1280x800; on a dock or
    # a TV (--auto-scale) everything is scaled by the actual resolution so the toast
    # keeps the same relative size.
    ui_k = 1.0
    if a.auto_scale:
        ui_k = max(0.5, min(4.0, min(screen_w / 1280.0, screen_h / 800.0)))
    card_w = float(a.w or sheet_w) * ui_k
    card_h = float(a.h or card_src_h) * ui_k
    fit = min(1.0, (screen_w * 0.94) / card_w, (screen_h * 0.6) / card_h)   # always fits
    card_w = max(1, int(round(card_w * fit)))
    card_h = max(1, int(round(card_h * fit)))
    margin = int(round(a.margin * ui_k))

    def _layer(index):
        pb = sheet.new_subpixbuf(0, index * card_src_h, sheet_w, card_src_h)
        if card_w != sheet_w or card_h != card_src_h:
            pb = pb.scale_simple(card_w, card_h, GdkPixbuf.InterpType.BILINEAR)
        return pb

    card_pb = _layer(0)
    card0 = Gdk.cairo_surface_create_from_pixbuf(card_pb, 1, None)
    card_noicon = icon_layer = None
    if has_layers:
        try:
            card_noicon = Gdk.cairo_surface_create_from_pixbuf(_layer(1), 1, None)
            icon_layer = Gdk.cairo_surface_create_from_pixbuf(_layer(2), 1, None)
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            card_noicon = icon_layer = None
    # Use the EXACT accent color the card was styled with (encoded in the PNG), so
    # a white theme bar is never mistaken for gold. Fall back to pixel-sampling.
    _ac = flags.get("accent", (0, 0, 0))
    if _ac[0] or _ac[1] or _ac[2]:
        accent = (_ac[0] / 255.0, _ac[1] / 255.0, _ac[2] / 255.0)
    else:
        accent = sample_accent(card_pb)
    # The user's "effect color" override; None = each effect's own default color.
    _fx = flags.get("fxcolor", (0, 0, 0))
    fxcol = ((_fx[0] / 255.0, _fx[1] / 255.0, _fx[2] / 255.0)
             if (_fx[0] or _fx[1] or _fx[2]) else None)
    # Deep accent-gradient stop (richer tone the rest of the card uses); = accent
    # when not provided.
    _ab = flags.get("accentb", (0, 0, 0))
    accent_b = ((_ab[0] / 255.0, _ab[1] / 255.0, _ab[2] / 255.0)
                if (_ab[0] or _ab[1] or _ab[2]) else accent)
    # Whole-card opacity (fades card + effects together); default fully opaque.
    card_opacity = max(0.0, min(1.0, flags.get("cardopacity", 100) / 100.0))
    # Theme glow colour (CSS bar pulse uses it) and whether the accent bar sits on top
    # (the "centered" layout: 4px top bar, no comet).
    _gl = flags.get("glow", (0, 0, 0))
    if flags.get("glowa", 0) > 0:
        glow_col = (_gl[0] / 255.0, _gl[1] / 255.0, _gl[2] / 255.0)
        glow_a = flags.get("glowa", 40) / 100.0
    else:
        glow_col, glow_a = (1.0, 1.0, 1.0), 0.4      # CSS: theme.glow || white .4
    has_card_glow = flags.get("glowa", 0) > 0        # CSS: box-shadow 0 0 16px glow
    acc_top = bool(flags.get("acctop", False))
    # The sheet is rendered at `rs` px per CSS px (2, or 3 for big screens), then
    # shown at card_w: rscale = display px per CSS px.
    _rs = float(flags.get("rs", 0) or 2)
    rscale = (_rs * card_w / sheet_w) if sheet_w else 1.0
    disp_radius = flags.get("radius", 0) * rscale
    bar_w = max(2.0, 5.0 * rscale)                 # accent bar: 5px CSS
    icon_r = min(flags.get("radius", 0), 8) * rscale  # icon/shockwave corner radius
    _ic = flags.get("icon", (0, 0, 0))
    icon_box = (_ic[0] * rscale, _ic[1] * rscale, _ic[2] * rscale)  # x, y, size (display px)
    log("icon_css=%s icon_box=%s rscale=%.2f accent=%s anim=%s"
        % (_ic, tuple(round(v, 1) for v in icon_box), rscale, _ac, flags.get("anim")))

    # Isolate the achievement icon as its own sprite so the "pop" (stamp) scales
    # ONLY the icon, cleanly, instead of re-scaling a slice of the whole card.
    icon_surf = None
    _ibx, _iby, _ibsz = icon_box
    if _ibsz > 0:
        try:
            icon_surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(round(_ibsz)), int(round(_ibsz)))
            _isc = cairo.Context(icon_surf)
            _isc.set_source_surface(card0, -_ibx, -_iby)
            _isc.paint()
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            icon_surf = None
    log("flags=%s card=%dx%d accent=%.2f,%.2f,%.2f r=%.1f"
        % ({k: v for k, v in flags.items() if v and k != "radius"}, card_w, card_h,
           accent[0], accent[1], accent[2], disp_radius))


    anim_id = flags.get("anim", "slide-down")
    fxset = flags.get("fx", set())
    ambient = flags.get("ambient", "")
    rare = bool(flags.get("rare", False))
    S = rscale                                    # display px per CSS px

    # ---------------------------------------------------------------------------
    # CSS-faithful animation engine. Every effect mirrors its CSS rule in
    # toastWindow.ts: same @keyframes, timing functions, delays, colours and sizes
    # (CSS px * S), so the over-game toast matches the in-panel preview.
    # ---------------------------------------------------------------------------
    def _bezier(p1x, p1y, p2x, p2y):
        def x_of(t):
            u = 1.0 - t
            return 3 * u * u * t * p1x + 3 * u * t * t * p2x + t * t * t

        def y_of(t):
            u = 1.0 - t
            return 3 * u * u * t * p1y + 3 * u * t * t * p2y + t * t * t

        def dx_of(t):
            u = 1.0 - t
            return 3 * u * u * p1x + 6 * u * t * (p2x - p1x) + 3 * t * t * (1 - p2x)

        def f(x):
            if x <= 0.0:
                return 0.0
            if x >= 1.0:
                return 1.0
            t = x
            for _ in range(8):
                d = x_of(t) - x
                if abs(d) < 1e-5:
                    return y_of(t)
                dd = dx_of(t)
                if abs(dd) < 1e-6:
                    break
                t = min(1.0, max(0.0, t - d / dd))
            lo, hi = 0.0, 1.0
            t = x
            for _ in range(30):
                if x_of(t) < x:
                    lo = t
                else:
                    hi = t
                t = (lo + hi) / 2.0
            return y_of(t)
        return f

    def LINEAR(x):
        return max(0.0, min(1.0, x))

    EASE = _bezier(0.25, 0.1, 0.25, 1.0)
    EASE_IN = _bezier(0.42, 0.0, 1.0, 1.0)
    EASE_OUT = _bezier(0.0, 0.0, 0.58, 1.0)
    EASE_IN_OUT = _bezier(0.42, 0.0, 0.58, 1.0)

    def prog(el, dur, delay=0.0, infinite=False, fill=True):
        """CSS iteration progress 0..1 at time el; None = before the delay with
        animation-fill-mode none (the element's base style applies)."""
        t = el - delay
        if t < 0:
            return 0.0 if fill else None
        if infinite:
            return (t % dur) / dur
        return min(1.0, t / dur)

    def kf(p, stops, timing):
        """One property's value at progress p. stops = [(offset, value), ...];
        the timing function applies per keyframe segment, as in CSS."""
        if p <= stops[0][0]:
            return stops[0][1]
        for (o0, v0), (o1, v1) in zip(stops, stops[1:]):
            if p <= o1:
                q = timing((p - o0) / (o1 - o0)) if o1 > o0 else 1.0
                if isinstance(v0, tuple):
                    return tuple(a + (b - a) * q for a, b in zip(v0, v1))
                return v0 + (v1 - v0) * q
        return stops[-1][1]

    def hx(h):
        h = h.lstrip("#")
        return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)

    # Soft (blurred) shapes: draw at 1/d scale, upscale smoothly (~gaussian blur of
    # sigma = d/2). Used for box-shadow / drop-shadow / text-shadow. Cached.
    _soft_cache = {}

    _BINOMIAL = ((-2, 1.0 / 16), (-1, 4.0 / 16), (0, 6.0 / 16), (1, 4.0 / 16), (2, 1.0 / 16))

    def _blur_pass(src, sw, sh, dx, dy):
        """One 5-tap binomial pass (std dev 1 px) along (dx, dy); premultiplied ADD."""
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh)
        c = cairo.Context(out)
        c.set_operator(cairo.OPERATOR_ADD)
        for k, wgt in _BINOMIAL:
            c.set_source_surface(src, k * dx, k * dy)
            c.paint_with_alpha(wgt)
        out.flush()
        return out

    def soft(key, sigma, w, h, draw):
        """The shape `draw` paints, blurred with a gaussian of std dev `sigma` (px).

        Drawn at a reduced size (sigma / 1.5 per px), blurred there with two binomial
        passes per axis (a near-perfect gaussian of ~1.4 px), then scaled back up
        bilinearly: smooth and round at any size, unlike one coarse downscale (which
        made blocky glows that also changed shape from one size to the next). Built
        once per size and cached; animate strength, not size, for smooth pulses."""
        sq = max(0.0, round(sigma * 2.0) / 2.0)
        ck = (key, sq)
        hit = _soft_cache.get(ck)
        if hit is not None:
            return hit
        m = int(3 * sq) + 6
        d = max(1.0, sq / 1.5)
        sw = max(1, int((w + 2 * m) / d) + 6)
        sh = max(1, int((h + 2 * m) / d) + 6)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh)
        c = cairo.Context(surf)
        c.scale(1.0 / d, 1.0 / d)
        c.translate(m, m)
        draw(c)
        surf.flush()
        if sq > 0.5:
            for _ in range(2):
                surf = _blur_pass(surf, sw, sh, 1, 0)
                surf = _blur_pass(surf, sw, sh, 0, 1)
        hit = (surf, d, m)
        if len(_soft_cache) > 600:
            _soft_cache.clear()
            _light_cache.clear()
        _soft_cache[ck] = hit
        return hit

    _light_cache = {}

    def _light(st, color=None):
        """`st` as pure light (see LIGHT): its own colours, or tinted with `color`."""
        ck = (id(st), color)
        hit = _light_cache.get(ck)
        if hit is None:
            surf = st[0]
            if color is not None:
                tinted = cairo.ImageSurface(cairo.FORMAT_ARGB32, surf.get_width(), surf.get_height())
                c = cairo.Context(tinted)
                c.set_source_rgb(*color)
                c.mask_surface(surf, 0, 0)
                surf = tinted
            hit = light_copy(surf)
            _light_cache[ck] = hit
        return hit[0]

    def paint_soft(cr, st, alpha, ox=0.0, oy=0.0):
        if alpha <= 0.001:
            return
        surf, d, m = st
        if LIGHT["on"]:
            surf = _light(st)
        cr.save()
        cr.translate(ox - m, oy - m)
        cr.scale(d, d)
        cr.set_source_surface(surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint_with_alpha(min(1.0, alpha))
        cr.restore()

    def _rrect_path(cr, x, y, w, h, r):
        r = max(0.0, min(r, w / 2.0, h / 2.0))
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
        cr.close_path()

    def _hsv(hue, s, v):
        i = int(hue / 60.0) % 6
        f = hue / 60.0 - int(hue / 60.0)
        p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
        return [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i]

    def _edge():
        # CSS .edgefx rect: inset .75px, corner radius = the card radius.
        inset = 0.75 * S
        w, h = card_w - 2 * inset, card_h - 2 * inset
        return inset, inset, w, h, max(0.0, min(disp_radius, w / 2.0, h / 2.0))

    def clip_card(cr):
        _rrect_path(cr, 0, 0, card_w, card_h, disp_radius)
        cr.clip()

    # --- entrance / exit: the exact CSS @keyframes from themes.ts ---------------
    # (dur ms, timing, {prop: stops}) ; props: op, tx, ty (CSS px), s, sy, br
    ENTRANCES = {
        "slide-down": (500, _bezier(.16, 1, .3, 1), {"op": [(0, 0.0), (1, 1.0)], "ty": [(0, -44.0), (1, 0.0)]}),
        "slide-up": (500, _bezier(.16, 1, .3, 1), {"op": [(0, 0.0), (1, 1.0)], "ty": [(0, 44.0), (1, 0.0)]}),
        "slide-left": (500, _bezier(.16, 1, .3, 1), {"op": [(0, 0.0), (1, 1.0)], "tx": [(0, -70.0), (1, 0.0)]}),
        "slide-right": (500, _bezier(.16, 1, .3, 1), {"op": [(0, 0.0), (1, 1.0)], "tx": [(0, 70.0), (1, 0.0)]}),
        "fade": (450, EASE, {"op": [(0, 0.0), (1, 1.0)]}),
        "pop": (450, _bezier(.2, 1.3, .4, 1), {"op": [(0, 0.0), (1, 1.0)], "s": [(0, 0.82), (1, 1.0)]}),
        "bounce": (600, _bezier(.2, .9, .3, 1.2), {"op": [(0, 0.0), (0.6, 1.0), (1, 1.0)],
                                                   "ty": [(0, -40.0), (0.6, 8.0), (1, 0.0)],
                                                   "s": [(0, 0.9), (0.6, 1.02), (1, 1.0)]}),
        "flip": (550, _bezier(.2, 1, .3, 1), {"op": [(0, 0.0), (1, 1.0)], "rx": [(0, -80.0), (1, 0.0)]}),
        "glow-in": (550, EASE_OUT, {"op": [(0, 0.0), (1, 1.0)], "s": [(0, 1.05), (1, 1.0)],
                                    "br": [(0, 0.8), (1, 0.0)]}),
    }
    enter_on = a.anim != "none"
    exit_ms = 340.0 if enter_on else 0.0               # CSS kf_out .34s ease-in
    tm = {"hold_end": max(0.0, a.dur_ms - exit_ms), "done": False}

    def card_state(el):
        """(opacity, tx, ty, scale, rotateX deg, brightness+) of the card at time el."""
        op, tx, ty, sc, rx, br = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
        if enter_on:
            dur, timing, props = ENTRANCES.get(anim_id, ENTRANCES["slide-down"])
            p = prog(el, dur)
            if p < 1.0:
                if "op" in props:
                    op = kf(p, props["op"], timing)
                if "tx" in props:
                    tx = kf(p, props["tx"], timing) * S
                if "ty" in props:
                    ty = kf(p, props["ty"], timing) * S
                if "s" in props:
                    sc = kf(p, props["s"], timing)
                if "rx" in props:                      # perspective(600px) rotateX(..)
                    rx = kf(p, props["rx"], timing)
                if "br" in props:
                    br = max(0.0, kf(p, props["br"], timing))
        hold_end = tm["hold_end"]
        if exit_ms and el > hold_end:                  # kf_out: fade up + shrink
            q = prog(el, exit_ms, hold_end)
            op *= kf(q, [(0, 1.0), (1, 0.0)], EASE_IN)
            ty += kf(q, [(0, 0.0), (1, -22.0)], EASE_IN) * S
            sc *= kf(q, [(0, 1.0), (1, 0.98)], EASE_IN)
        return max(0.0, min(1.0, op)), tx, ty, sc, rx, br

    # --- card outer glow: CSS box-shadow (theme glow, or the rare trglow pulse) ---
    def card_shadow(cr, color, alpha, blur_css):
        if blur_css <= 0 or alpha <= 0.002:
            return
        sigma = blur_css * S / 2.0

        def draw(c):
            _rrect_path(c, 0, 0, card_w, card_h, disp_radius)
            c.set_source_rgb(*color)
            c.fill()
        st = soft(("cardshadow", color), sigma, card_w, card_h, draw)
        cr.save()
        big = 6 * sigma + 20
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)     # never painted under the box
        cr.rectangle(-big, -big, card_w + 2 * big, card_h + 2 * big)
        _rrect_path(cr, 0, 0, card_w, card_h, disp_radius)
        cr.clip()
        paint_soft(cr, st, alpha)
        cr.restore()

    def fx_card_glow(el, cr):
        if rare:                                       # trglow 2.6s ease-in-out .5s infinite
            p = prog(el, 2600, 500, infinite=True, fill=False)
            if p is not None:
                # a tight and a wide glow of fixed size, cross-fading: a calm breath
                s_ = kf(p, [(0, 0.0), (0.5, 1.0), (1, 0.0)], EASE_IN_OUT)
                card_shadow(cr, accent_b, 0.12 + 0.36 * s_, 30.0)
                card_shadow(cr, accent_b, 0.48 + 0.14 * s_, 12.0)
                return
        if has_card_glow:                              # static: box-shadow 0 0 16px glow
            card_shadow(cr, glow_col, glow_a, 16.0)

    # --- outline group ----------------------------------------------------------
    def _conic_color(u):
        # conic-gradient(A, B, A, B, A): stops at 0, 25, 50, 75, 100%
        u = u % 1.0
        seg = int(u * 4)
        f = u * 4 - seg
        c0, c1 = (accent, accent_b) if seg % 2 == 0 else (accent_b, accent)
        return tuple(a + (b - a) * f for a, b in zip(c0, c1))

    _conic = {}

    def fx_border(el, cr):
        # CSS .brd: a 2px ring (inset -1px, clipped by the card -> 1px visible inside
        # the edge) filled with a conic-gradient(A,B,A,B,A) rotating 360deg / 3.2s.
        cx, cy = card_w / 2.0, card_h / 2.0
        if "mesh" not in _conic:
            R = math.hypot(card_w, card_h)
            mp = cairo.MeshPattern()
            n = 48
            for k in range(n):
                a0, a1 = 2 * math.pi * k / n, 2 * math.pi * (k + 1) / n
                c0, c1 = _conic_color(k / float(n)), _conic_color((k + 1) / float(n))
                mp.begin_patch()
                mp.move_to(cx, cy)
                mp.line_to(cx + R * math.sin(a0), cy - R * math.cos(a0))
                mp.line_to(cx + R * math.sin(a1), cy - R * math.cos(a1))
                mp.line_to(cx, cy)
                mp.set_corner_color_rgb(0, *c0)
                mp.set_corner_color_rgb(1, *c0)
                mp.set_corner_color_rgb(2, *c1)
                mp.set_corner_color_rgb(3, *c1)
                mp.end_patch()
            _conic["mesh"] = mp
        mp = _conic["mesh"]
        ang = 2 * math.pi * prog(el, 3200, infinite=True)
        m = cairo.Matrix()
        m.translate(cx, cy)
        m.rotate(-ang)
        m.translate(-cx, -cy)
        mp.set_matrix(m)
        cr.save()
        clip_card(cr)
        _rrect_path(cr, 0.5 * S, 0.5 * S, card_w - S, card_h - S, max(0.0, disp_radius - 0.5 * S))
        cr.set_line_width(1.0 * S)
        cr.set_source(mp)
        cr.stroke()
        cr.restore()

    def _edge_soft(key, sigma, width):
        x, y, w, h, r = _edge()

        def draw(c):
            _rrect_path(c, x, y, w, h, r)
            c.set_line_width(width)
            c.set_source_rgb(1, 1, 1)
            c.stroke()
        return soft(("edge", key, round(width, 2)), sigma, card_w, card_h, draw)

    def _paint_tinted(cr, st, color, alpha):
        # paint a white soft shape tinted with `color` at `alpha`
        surf, d, m = st
        cr.save()
        cr.translate(-m, -m)
        cr.scale(d, d)
        if LIGHT["on"]:
            cr.set_source_surface(_light(st, tuple(color)), 0, 0)
            cr.get_source().set_filter(cairo.FILTER_BILINEAR)
            cr.paint_with_alpha(min(1.0, alpha))
            cr.restore()
            return
        cr.set_source_rgba(color[0], color[1], color[2], min(1.0, alpha))
        pat = cairo.SurfacePattern(surf)
        pat.set_filter(cairo.FILTER_BILINEAR)
        cr.mask(pat)
        cr.restore()

    def _edge_stroke(cr, color, alpha, width):
        x, y, w, h, r = _edge()
        _rrect_path(cr, x, y, w, h, r)
        cr.set_line_width(width)
        cr.set_source_rgba(color[0], color[1], color[2], alpha)
        cr.stroke()

    def fx_edgepulse(el, cr):
        # CSS .epulse rect: stroke accB 2.5px; epulse 2.6s ease-in-out infinite:
        # 0/100% drop-shadow(0 0 4px accB .55) drop-shadow(0 0 13px accA .15) opacity .86
        # 50%    drop-shadow(0 0 4px accB 1)   drop-shadow(0 0 13px accA .85) opacity 1
        # Both glows keep their size; only their strength breathes (smooth, no throb).
        p = prog(el, 2600, infinite=True)
        s_ = kf(p, [(0, 0.0), (0.5, 1.0), (1, 0.0)], EASE_IN_OUT)
        op = 0.86 + 0.14 * s_
        w = 2.5 * S
        cr.push_group()
        _paint_tinted(cr, _edge_soft("ds13", 13.0 * S / 2.0, w), accent, 0.15 + 0.70 * s_)
        _paint_tinted(cr, _edge_soft("ds4", 4.0 * S / 2.0, w), accent_b, 0.55 + 0.45 * s_)
        _edge_stroke(cr, accent_b, 1.0, w)
        cr.pop_group_to_source()
        cr.paint_with_alpha(op)

    def fx_edgerainbow(el, cr):
        # CSS .erain rect: stroke accB 2.5px, drop-shadow 4px -> 5px, hue-rotate
        # 0 -> 360deg over 4s linear (the shadow rotates too).
        p = prog(el, 4000, infinite=True)
        col = _hue_rotate(accent_b, 360.0 * p)
        w = 2.5 * S
        _paint_tinted(cr, _edge_soft("ds4", (4.0 + p) * S / 2.0, w), col, 1.0)
        _edge_stroke(cr, col, 1.0, w)

    glow_cache = {}   # perimeter points for the glowline (computed once)

    def fx_glowline(el, cr):
        x, y, w, h, r = _edge()
        if w <= 0 or h <= 0:
            return
        if "pts" not in glow_cache:
            pts, total = rr_perimeter(x, y, w, h, r)
            glow_cache["pts"] = pts
            glow_cache["total"] = total
        pts = glow_cache["pts"]
        total = glow_cache["total"]
        if total <= 0:
            return
        # Match the rest of the card's gold: the GLOW uses the deep accent stop
        # (accent_b, like CSS gbase), the bright running core uses the light stop
        # (accent, like CSS grun). Full saturation, never whitened -> vivid, not faded.
        glow = accent_b
        core = accent
        seg = total * 0.22                                 # CSS dasharray 22/78
        head = ((el % 2300.0) / 2300.0) * total            # clockwise travel (gline 2.3s)
        wpts = window_poly(pts, total, head, seg)          # wraps the seam smoothly

        # Diffuse glow via a REAL blur: draw the line into a low-res surface, then
        # scale it back up with interpolation -> a soft, spread-out light (layered
        # hard strokes always looked too solid). A thin crisp core goes on top.
        margin = 34.0
        down = 7                                            # bigger = more diffuse
        sw = max(1, int(round((card_w + 2 * margin) / down)))
        sh = max(1, int(round((card_h + 2 * margin) / down)))
        gsurf = cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh)
        gx = cairo.Context(gsurf)
        gx.scale(1.0 / down, 1.0 / down)
        gx.translate(margin, margin)                        # card coords -> surface
        gx.set_line_join(cairo.LINE_JOIN_ROUND)
        gx.set_line_cap(cairo.LINE_CAP_ROUND)
        poly_path(gx, pts)                                  # faint continuous halo
        gx.set_line_width(7.0)
        gx.set_source_rgba(glow[0], glow[1], glow[2], 0.5)
        gx.stroke()
        if len(wpts) >= 2:                                  # brighter travelling blob
            poly_path(gx, wpts)
            gx.set_line_width(17.0)
            gx.set_source_rgba(glow[0], glow[1], glow[2], 0.85)
            gx.stroke()
            poly_path(gx, wpts)
            gx.set_line_width(6.0)
            gx.set_source_rgba(core[0], core[1], core[2], 1.0)
            gx.stroke()
        gsurf.flush()
        if LIGHT["on"]:                                     # pure light under gamescope blur
            gsurf, _gbuf = light_copy(gsurf)
        cr.save()
        cr.translate(-margin, -margin)
        cr.scale(down, down)
        cr.set_source_surface(gsurf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)       # smooth upscale = blur
        cr.paint_with_alpha(0.9)
        cr.restore()

        # Thin crisp line on top so the outline itself stays defined.
        cr.save()
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        poly_path(cr, pts)
        cr.set_line_width(1.5)
        cr.set_source_rgba(glow[0], glow[1], glow[2], 0.45)
        cr.stroke()
        if len(wpts) >= 2:
            poly_path(cr, wpts)
            cr.set_line_width(2.2)
            cr.set_source_rgba(core[0], core[1], core[2], 0.95)
            cr.stroke()
        cr.restore()

    # --- particles group --------------------------------------------------------
    def _soft_disk(color, radius, sigma):
        def draw(c):
            c.arc(radius, radius, radius, 0, 2 * math.pi)
            c.set_source_rgb(*color)
            c.fill()
        return soft(("disk", color, round(radius, 2)), sigma, 2 * radius, 2 * radius, draw)

    SPARKS = [(12, 24), (82, 16), (56, 80), (90, 66), (30, 86), (70, 38)]

    def fx_sparkles(el, cr):
        # CSS .spark: 5px dot (fx colour or #ffe9a8), box-shadow 0 0 6px g1, 0 0 10px
        # g2; twinkle 1.7s ease-in-out infinite both, delay i*.28s:
        # 0/100% opacity 0 scale .4 ; 50% opacity 1 scale 1.1.
        dot = fxcol or hx("ffe9a8")
        g1 = fxcol or hx("ffd166")
        g2, g2a = (fxcol, 0.6) if fxcol else ((1.0, 200 / 255.0, 90 / 255.0), 0.6)
        rad = 2.5 * S
        for i, (lx, ty) in enumerate(SPARKS):
            p = prog(el, 1700, i * 280, infinite=True)
            s_ = kf(p, [(0, 0.0), (0.5, 1.0), (1, 0.0)], EASE_IN_OUT)
            if s_ <= 0.01:
                continue
            sc = 0.4 + 0.7 * s_
            cx, cy = lx / 100.0 * card_w + rad, ty / 100.0 * card_h + rad
            cr.save()
            cr.translate(cx, cy)
            cr.scale(sc, sc)
            cr.translate(-rad, -rad)
            paint_soft(cr, _soft_disk(g2, rad, 5.0 * S), g2a * s_)
            paint_soft(cr, _soft_disk(g1, rad, 3.0 * S), s_)
            cr.arc(rad, rad, rad, 0, 2 * math.pi)
            cr.set_source_rgba(dot[0], dot[1], dot[2], s_)
            cr.fill()
            cr.restore()

    STARS = [(8, 30), (22, 72), (40, 16), (52, 84), (66, 28), (78, 66), (88, 20), (94, 54),
             (16, 50), (72, 48), (34, 62), (60, 74)]

    def _star_path(c, r):
        # the U+2726 four-pointed star: concave sides between 4 long points
        k = r * 0.22
        c.move_to(0, -r)
        c.curve_to(k * 0.4, -k, k, -k * 0.4, r, 0)
        c.curve_to(k, k * 0.4, k * 0.4, k, 0, r)
        c.curve_to(-k * 0.4, k, -k, k * 0.4, -r, 0)
        c.curve_to(-k, -k * 0.4, -k * 0.4, -k, 0, -r)
        c.close_path()

    def _soft_star(color, r, sigma):
        def draw(c):
            c.translate(r, r)
            _star_path(c, r)
            c.set_source_rgb(*color)
            c.fill()
        return soft(("star", color, round(r, 2)), sigma, 2 * r, 2 * r, draw)

    def fx_stars(el, cr):
        # CSS .star: the glyph ✦ 12px (fx colour or #fff3c4), text-shadow 0 0 6px g1,
        # 0 0 12px g2; startw 1.6s ease-in-out infinite both, delay i*.15s:
        # 0/100% opacity 0 scale .3 rotate 0 ; 50% opacity 1 scale 1 rotate 28deg.
        col = fxcol or hx("fff3c4")
        g1 = fxcol or hx("ffe08a")
        g2, g2a = (fxcol, 0.8) if fxcol else ((1.0, 210 / 255.0, 120 / 255.0), 0.8)
        r = 6.6 * S                                   # glyph half-height at 12px
        box_w, box_h = 11.0 * S, 12.0 * S             # glyph advance x line box
        for i, (lx, ty) in enumerate(STARS):
            p = prog(el, 1600, i * 150, infinite=True)
            s_ = kf(p, [(0, 0.0), (0.5, 1.0), (1, 0.0)], EASE_IN_OUT)
            if s_ <= 0.01:
                continue
            sc = 0.3 + 0.7 * s_
            cx = lx / 100.0 * card_w + box_w / 2.0
            cy = ty / 100.0 * card_h + box_h / 2.0
            cr.save()
            cr.translate(cx, cy)
            cr.rotate(math.radians(28.0 * s_))
            cr.scale(sc, sc)
            cr.translate(-r, -r)
            paint_soft(cr, _soft_star(g2, r, 6.0 * S), g2a * s_)
            paint_soft(cr, _soft_star(g1, r, 3.0 * S), s_)
            cr.translate(r, r)
            _star_path(cr, r)
            cr.set_source_rgba(col[0], col[1], col[2], s_)
            cr.fill()
            cr.restore()

    CONF_X = [10, 24, 38, 52, 66, 80, 92]

    def fx_confetti(el, cr):
        # CSS .conf: 6x9 pieces, conf (1.5 + (i%3)*.2)s ease-in infinite both,
        # delay i*.07s: top -10px -> 112%, rotate 0 -> 380deg, opacity 0 -> 1 (10%) -> 0.
        # Keeps falling for the whole toast; the varied speeds keep it from looping as a block.
        cols = [fxcol] if fxcol else [hx("ffd166"), hx("ff7a1a"), hx("4fb6ff"),
                                      hx("9cff9c"), hx("ff6ad0"), hx("c89cff")]
        cr.save()
        clip_card(cr)
        for i, lx in enumerate(CONF_X):
            p = prog(el, 1500 + (i % 3) * 200, i * 70, infinite=True)
            op = kf(p, [(0, 0.0), (0.1, 1.0), (1, 0.0)], EASE_IN)
            if op <= 0.01:
                continue
            top = kf(p, [(0, -10.0 * S), (1, 1.12 * card_h)], EASE_IN)
            rot = kf(p, [(0, 0.0), (1, 380.0)], EASE_IN)
            col = cols[i % len(cols)]
            cr.save()
            cr.translate(lx / 100.0 * card_w + 3.0 * S, top + 4.5 * S)
            cr.rotate(math.radians(rot))
            cr.rectangle(-3.0 * S, -4.5 * S, 6.0 * S, 9.0 * S)
            cr.set_source_rgba(col[0], col[1], col[2], op)
            cr.fill()
            cr.restore()
        cr.restore()

    RAIN_X = [8, 20, 31, 44, 56, 68, 80, 90, 15, 50, 85]

    def _drop_path(c, w, h):
        # border-radius 50%/60% 60% 42% 42%: a droplet, rounder at the bottom
        rx = w / 2.0
        c.move_to(0, h * 0.6)
        c.curve_to(0, h * 0.25, rx * 0.45, 0, rx, 0)
        c.curve_to(rx * 1.55, 0, w, h * 0.25, w, h * 0.6)
        c.curve_to(w, h * 0.84, w * 0.78, h, rx, h)
        c.curve_to(w * 0.22, h, 0, h * 0.84, 0, h * 0.6)
        c.close_path()

    def fx_bloodrain(el, cr):
        # CSS .brain: 5x9 droplets, brain (1.4 + (i%4)*.18)s ease-in infinite both,
        # delay i*.09s: top -12px -> 112%, opacity 0 -> 1 (12%) -> .15; #5a0000 ->
        # blood, glow 4px. Rains for the whole toast.
        bc = fxcol or hx("ff2a2a")
        dark = hx("5a0000")
        w, h = 5.0 * S, 9.0 * S
        cr.save()
        clip_card(cr)
        for i, lx in enumerate(RAIN_X):
            p = prog(el, 1400 + (i % 4) * 180, i * 90, infinite=True)
            op = kf(p, [(0, 0.0), (0.12, 1.0), (1, 0.15)], EASE_IN)
            if op <= 0.01:
                continue
            top = kf(p, [(0, -12.0 * S), (1, 1.12 * card_h)], EASE_IN)
            x = lx / 100.0 * card_w
            glow = soft(("drop", bc, round(w, 2)), 2.0 * S, w, h,
                        lambda c: (_drop_path(c, w, h), c.set_source_rgb(*bc), c.fill()))
            paint_soft(cr, glow, 0.5 * op, x, top)
            cr.save()
            cr.translate(x, top)
            g = cairo.LinearGradient(0, 0, 0, h)
            g.add_color_stop_rgba(0.0, dark[0], dark[1], dark[2], op)
            g.add_color_stop_rgba(1.0, bc[0], bc[1], bc[2], op)
            _drop_path(cr, w, h)
            cr.set_source(g)
            cr.fill()
            cr.restore()
        cr.restore()

    # --- flair -----------------------------------------------------------------
    DRIP_X = [12, 30, 50, 68, 86]

    def fx_blooddrip(el, cr):
        # CSS .blood: 4px wide, bdrip 2.8s ease-in infinite, delay i*.5s: top -2px ->
        # 100%, height 0 -> 16px (55%) -> 8px, opacity 0 -> .95 (10%) -> 0; rounded
        # bottom, #5a0000 -> blood, glow 5px.
        bc = fxcol or hx("ff2a2a")
        dark = hx("5a0000")
        w = 4.0 * S
        cr.save()
        clip_card(cr)
        for i, lx in enumerate(DRIP_X):
            p = prog(el, 2800, i * 500, infinite=True, fill=False)
            if p is None:
                continue                              # base style: height 0 (invisible)
            op = kf(p, [(0, 0.0), (0.1, 0.95), (1, 0.0)], EASE_IN)
            h = kf(p, [(0, 0.0), (0.55, 16.0), (1, 8.0)], EASE_IN) * S
            if op <= 0.01 or h <= 0.3:
                continue
            top = kf(p, [(0, -2.0 * S), (1, float(card_h))], EASE_IN)
            x = lx / 100.0 * card_w

            def shape(c, ww=w, hh=h):
                rb = min(ww / 2.0, ww * 0.6)
                c.move_to(0, 0)
                c.line_to(ww, 0)
                c.line_to(ww, max(0.0, hh - hh * 0.6))
                c.curve_to(ww, hh, 0, hh, 0, max(0.0, hh - hh * 0.6))
                c.close_path()
                return rb
            cr.save()
            cr.translate(x, top)
            glow = soft(("drip", bc, round(h, 1)), 2.5 * S, w, h,
                        lambda c: (shape(c), c.set_source_rgb(*bc), c.fill()))
            paint_soft(cr, glow, 0.6 * op)
            g = cairo.LinearGradient(0, 0, 0, h)
            g.add_color_stop_rgba(0.0, dark[0], dark[1], dark[2], op)
            g.add_color_stop_rgba(1.0, bc[0], bc[1], bc[2], op)
            shape(cr)
            cr.set_source(g)
            cr.fill()
            cr.restore()
        cr.restore()

    def fx_comet(el, cr):
        # CSS .comet: 4x15 capsule at left:-1px, white(.9) -> accB(.3), box-shadow
        # 0 0 7px accA .7, 0 0 16px accB .5, 0 0 26px accB .28; comet 2.6s ease-in-out
        # .4s infinite both: top -18px -> 100%, opacity 0 -> .9 (14%) -> .9 (86%) -> 0.
        p = prog(el, 2600, 400, infinite=True)
        op = kf(p, [(0, 0.0), (0.14, 0.9), (0.86, 0.9), (1, 0.0)], EASE_IN_OUT)
        if op <= 0.01:
            return
        top = kf(p, [(0, -18.0 * S), (1, float(card_h))], EASE_IN_OUT)
        w, h, r = 4.0 * S, 15.0 * S, 3.0 * S
        x = -1.0 * S

        def cap(c, col):
            _rrect_path(c, 0, 0, w, h, r)
            c.set_source_rgb(*col)
            c.fill()
        cr.save()
        clip_card(cr)
        cr.push_group()
        paint_soft(cr, soft(("comet", accent_b, 26), 13.0 * S, w, h, lambda c: cap(c, accent_b)), 0.28, x, top)
        paint_soft(cr, soft(("comet", accent_b, 16), 8.0 * S, w, h, lambda c: cap(c, accent_b)), 0.5, x, top)
        paint_soft(cr, soft(("comet", accent, 7), 3.5 * S, w, h, lambda c: cap(c, accent)), 0.7, x, top)
        g = cairo.LinearGradient(0, top, 0, top + h)
        g.add_color_stop_rgba(0.0, 1, 1, 1, 0.9)
        g.add_color_stop_rgba(1.0, accent_b[0], accent_b[1], accent_b[2], 0.3)
        _rrect_path(cr, x, top, w, h, r)
        cr.set_source(g)
        cr.fill()
        cr.pop_group_to_source()
        cr.paint_with_alpha(op)
        cr.restore()

    GLINT_T = EASE_IN

    def fx_glint(el, cr):
        # CSS .glint: top -20%, width 26%, height 140%, rotate(18deg), white .55 band,
        # glint 1.2s ease-in .25s both: left -35% -> 135%.
        p = prog(el, 1200, 250)
        if p <= 0.0 or p >= 1.0:
            return
        left = kf(p, [(0, -0.35), (1, 1.35)], GLINT_T)
        bw, bh = 0.26 * card_w, 1.40 * card_h
        cr.save()
        clip_card(cr)
        cr.translate((left + 0.13) * card_w, 0.5 * card_h)
        cr.rotate(math.radians(18))
        g = cairo.LinearGradient(-bw / 2.0, 0, bw / 2.0, 0)
        g.add_color_stop_rgba(0.0, 1, 1, 1, 0.0)
        g.add_color_stop_rgba(0.5, 1, 1, 1, 0.55)
        g.add_color_stop_rgba(1.0, 1, 1, 1, 0.0)
        cr.rectangle(-bw / 2.0, -bh / 2.0, bw, bh)
        cr.set_source(g)
        cr.fill()
        cr.restore()

    def fx_flash(el, cr):
        # CSS .flash: radial-gradient(circle at 50% 35%, colour .65, transparent 62%)
        # (farthest-corner circle), flashin .75s ease-out both: opacity 0 -> 1 (14%) -> 0.
        p = prog(el, 750)
        op = kf(p, [(0, 0.0), (0.14, 1.0), (1, 0.0)], EASE_OUT)
        if op <= 0.01:
            return
        fc = fxcol or (1.0, 224 / 255.0, 150 / 255.0)
        cx, cy = card_w * 0.5, card_h * 0.35
        rad = 0.62 * math.hypot(card_w * 0.5, card_h * 0.65)
        g = cairo.RadialGradient(cx, cy, 0, cx, cy, rad)
        g.add_color_stop_rgba(0.0, fc[0], fc[1], fc[2], 0.65 * op)
        g.add_color_stop_rgba(1.0, fc[0], fc[1], fc[2], 0.0)
        cr.save()
        clip_card(cr)
        cr.set_source(g)
        cr.paint()
        cr.restore()

    def fx_shimmer(el, cr):
        # Rare: .card::after 40% wide band, linear-gradient(100deg, transparent,
        # white .18, transparent), skewX(-18deg); sweep 2.6s ease-in-out .8s infinite:
        # left -60% -> 130% (0..60%), then rests off-card.
        p = prog(el, 2600, 800, infinite=True, fill=False)
        if p is None or p >= 0.6:
            return
        left = kf(p, [(0, -0.60), (0.6, 1.30)], EASE_IN_OUT)
        bw = 0.40 * card_w
        a = math.radians(100)
        dx, dy = math.sin(a), -math.cos(a)
        ln = abs(bw * dx) + abs(card_h * dy)
        cr.save()
        clip_card(cr)
        cr.translate((left + 0.20) * card_w, card_h / 2.0)
        cr.transform(cairo.Matrix(1, 0, math.tan(math.radians(-18)), 1, 0, 0))
        g = cairo.LinearGradient(-dx * ln / 2, -dy * ln / 2, dx * ln / 2, dy * ln / 2)
        g.add_color_stop_rgba(0.0, 1, 1, 1, 0.0)
        g.add_color_stop_rgba(0.5, 1, 1, 1, 0.18)
        g.add_color_stop_rgba(1.0, 1, 1, 1, 0.0)
        cr.rectangle(-bw / 2.0, -card_h / 2.0, bw, card_h)
        cr.set_source(g)
        cr.fill()
        cr.restore()

    STAMP_T = _bezier(.2, 1.5, .45, 1)
    stamp_on = "stamp" in fxset

    def icon_state(el):
        """(scale, opacity) of .icwrap — CSS icstamp .55s cubic-bezier(.2,1.5,.45,1)
        .08s both: 0% opacity 0 scale .4 ; 60% scale 1.12 ; 100% opacity 1 scale 1."""
        if not stamp_on:
            return 1.0, 1.0
        p = prog(el, 550, 80)
        if p >= 1.0:
            return 1.0, 1.0
        return (kf(p, [(0, 0.4), (0.6, 1.12), (1, 1.0)], STAMP_T),
                max(0.0, min(1.0, kf(p, [(0, 0.0), (1, 1.0)], STAMP_T))))

    def icon_scale(el):
        return icon_state(el)[0]

    def stamp_active(el):
        """True while the icon is mid-pop and we can draw it from its own layer."""
        return stamp_on and icon_layer is not None and prog(el, 550, 80) < 1.0

    def fx_stamp(el, cr):
        ix, iy, isz = icon_box
        cx, cy = ix + isz / 2.0, iy + isz / 2.0
        sc, op = icon_state(el)
        if icon_layer is not None:                    # faithful: icon grows in from .4x
            if not stamp_active(el) or op <= 0.003:
                return
            cr.save()
            cr.translate(cx, cy)
            cr.scale(sc, sc)
            cr.translate(-cx, -cy)
            cr.set_source_surface(icon_layer, 0, 0)
            cr.paint_with_alpha(op)
            cr.restore()
            return
        if icon_surf is None or sc <= 1.003:          # fallback: only the overshoot bump
            return
        cr.save()
        cr.translate(cx, cy)
        cr.scale(sc, sc)
        cr.translate(-cx, -cy)
        cr.set_source_surface(icon_surf, ix, iy)
        cr.paint()
        cr.restore()

    SHOCK_T = EASE_OUT

    def fx_shockwave(el, cr):
        # CSS .icwrap::after: the icon box, border 2px accA (inside the box), radius
        # min(radius,8); shock .8s ease-out .2s both: opacity .7 -> 0, scale 1 -> 1.8.
        ix, iy, isz = icon_box
        if isz <= 0:
            return
        p = prog(el, 800, 200)
        if p <= 0.0 or p >= 1.0:
            return
        op = kf(p, [(0, 0.7), (1, 0.0)], SHOCK_T)
        sc = kf(p, [(0, 1.0), (1, 1.8)], SHOCK_T) * icon_scale(el)   # child of .icwrap
        cx, cy = ix + isz / 2.0, iy + isz / 2.0
        cr.save()
        cr.translate(cx, cy)
        cr.scale(sc, sc)
        cr.translate(-cx, -cy)
        _rrect_path(cr, ix + S, iy + S, isz - 2 * S, isz - 2 * S, max(0.0, icon_r - S))
        cr.set_line_width(2.0 * S)
        cr.set_source_rgba(accent[0], accent[1], accent[2], op)
        cr.stroke()
        cr.restore()

    # Ambient on the accent bar: each mode mirrors its CSS keyframes exactly ---------
    def _bar_rect():
        if acc_top:                                    # centered layout: 4px top bar
            return 0.0, 0.0, float(card_w), 4.0 * rscale
        return 0.0, 0.0, bar_w, float(card_h)

    def _bar_bg():
        # Card colour right beside the bar (what shows through it when it fades).
        try:
            nch = card_pb.get_n_channels()
            rs = card_pb.get_rowstride()
            px = card_pb.get_pixels()
            _bx, _by, bw, bh = _bar_rect()
            x = int(card_w / 2) if acc_top else int(bw + 3 * rscale)
            y = int(bh + 3 * rscale) if acc_top else int(card_h / 2)
            idx = y * rs + x * nch
            return (px[idx] / 255.0, px[idx + 1] / 255.0, px[idx + 2] / 255.0)
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            return (0.04, 0.04, 0.05)

    bar_bg_col = _bar_bg()

    def _hue_rotate(c, deg):
        # The CSS filter hue-rotate() matrix (not an HSV rotation).
        a = math.radians(deg)
        co, si = math.cos(a), math.sin(a)
        r, g, b = c
        rr = ((0.213 + 0.787 * co - 0.213 * si) * r + (0.715 - 0.715 * co - 0.715 * si) * g
              + (0.072 - 0.072 * co + 0.928 * si) * b)
        gg = ((0.213 - 0.213 * co + 0.143 * si) * r + (0.715 + 0.285 * co + 0.140 * si) * g
              + (0.072 - 0.072 * co - 0.283 * si) * b)
        bb = ((0.213 - 0.213 * co - 0.787 * si) * r + (0.715 - 0.715 * co + 0.715 * si) * g
              + (0.072 + 0.928 * co + 0.072 * si) * b)
        return tuple(max(0.0, min(1.0, v)) for v in (rr, gg, bb))

    def _paint_bar(cr, src):
        bx, by, bw, bh = _bar_rect()
        cr.save()
        cr.rectangle(bx, by, bw, bh)
        cr.clip()
        cr.set_source(src)
        cr.mask_surface(card0, 0, 0)                   # keep the card's rounded corners
        cr.restore()

    def fx_bar(el, cr, mode):
        _bx, _by, bw, bh = _bar_rect()
        along = bw if acc_top else bh                  # bar length
        if mode == "pulse":
            # CSS amb_pulse: box-shadow 0 0 6px -> 16px (2.6s) in the THEME GLOW colour,
            # painted OUTSIDE the bar (never over it); the card clips it, so it shows as
            # a soft glow spilling onto the card beside the bar.
            t = 0.5 - 0.5 * math.cos(el / 2600.0 * 2 * math.pi)   # 6px at 0%, 16px at 50%
            blur = (6.0 + 10.0 * t) * rscale
            g0, g1, g2 = glow_col
            peak = glow_a * 0.5                        # a blurred shadow is ~50% at the edge
            cr.save()
            if acc_top:
                cr.rectangle(0, bh, card_w, blur)
                grad = cairo.LinearGradient(0, bh, 0, bh + blur)
            else:
                cr.rectangle(bw, 0, blur, card_h)
                grad = cairo.LinearGradient(bw, 0, bw + blur, 0)
            cr.clip()
            grad.add_color_stop_rgba(0.0, g0, g1, g2, peak)
            grad.add_color_stop_rgba(0.45, g0, g1, g2, peak * 0.37)
            grad.add_color_stop_rgba(1.0, g0, g1, g2, 0.0)
            cr.set_source(grad)
            cr.mask_surface(card0, 0, 0)
            cr.restore()
            return
        if mode == "flow":
            # CSS amb_flow: the bar's own gradient A->B->A (background-size 300%) scrolls
            # along it, 6x the bar length every 2.6s (2 full colour periods).
            period = 3.0 * along
            off = ((el / 2600.0) * 6.0 * along) % period
            if acc_top:
                grad = cairo.LinearGradient(off - period, 0, off, 0)
            else:
                grad = cairo.LinearGradient(0, off - period, 0, off)
            grad.set_extend(cairo.EXTEND_REPEAT)
            grad.add_color_stop_rgb(0.0, *accent)
            grad.add_color_stop_rgb(0.5, *accent_b)
            grad.add_color_stop_rgb(1.0, *accent)
            _paint_bar(cr, grad)
            return
        if mode == "hue":
            # CSS amb_hue: hue-rotate(0 -> 360deg) of the bar's A->B gradient over 4s.
            deg = (el / 4000.0 * 360.0) % 360.0
            c0, c1 = _hue_rotate(accent, deg), _hue_rotate(accent_b, deg)
            grad = (cairo.LinearGradient(0, 0, along, 0) if acc_top
                    else cairo.LinearGradient(0, 0, 0, along))
            grad.add_color_stop_rgb(0.0, *c0)
            grad.add_color_stop_rgb(1.0, *c1)
            _paint_bar(cr, grad)
            return
        # breathe -- CSS amb_breathe: the bar's opacity .7 <-> 1 (2.8s), so the card shows
        # through it: blend the card colour beside the bar back over it by (1 - opacity).
        op = 0.85 - 0.15 * math.cos(el / 2800.0 * 2 * math.pi)  # .7 at 0%, 1 at 50%
        cover = 1.0 - op
        if cover > 0.005:
            _paint_bar(cr, cairo.SolidPattern(bar_bg_col[0], bar_bg_col[1], bar_bg_col[2], cover))

    # --- water (royal blue by default, or the fx color) --------------------------
    WATER = hx("4169e1")
    WRAIN_X = [6, 17, 27, 38, 49, 60, 71, 82, 92, 12, 44, 77]

    def fx_waterrain(el, cr):
        # CSS .wrain: 4x10 droplets, wrain (1.0 + (i%4)*.14)s linear infinite both,
        # delay i*.08s: top -12px -> 112%, translateX 0 -> -14px, rotate -12deg,
        # opacity 0 -> .95 (10%) -> .2; color .35 -> 1, a white glint, glow 4px.
        wc = fxcol or WATER
        w, h = 4.0 * S, 10.0 * S
        cr.save()
        clip_card(cr)
        for i, lx in enumerate(WRAIN_X):
            p = prog(el, 1000 + (i % 4) * 140, i * 80, infinite=True)
            op = kf(p, [(0, 0.0), (0.1, 0.95), (1, 0.2)], LINEAR)
            if op <= 0.01:
                continue
            top = kf(p, [(0, -12.0 * S), (1, 1.12 * card_h)], LINEAR)
            dx = kf(p, [(0, 0.0), (1, -14.0 * S)], LINEAR)
            x = lx / 100.0 * card_w + dx
            glow = soft(("wdrop", wc, round(w, 2)), 2.0 * S, w, h,
                        lambda c: (_drop_path(c, w, h), c.set_source_rgb(*wc), c.fill()))
            cr.save()
            cr.translate(x + w / 2.0, top + h / 2.0)
            cr.rotate(math.radians(-12.0))
            cr.translate(-w / 2.0, -h / 2.0)
            paint_soft(cr, glow, 0.55 * op)
            g = cairo.LinearGradient(0, 0, 0, h)
            g.add_color_stop_rgba(0.0, wc[0], wc[1], wc[2], 0.35 * op)
            g.add_color_stop_rgba(1.0, wc[0], wc[1], wc[2], op)
            _drop_path(cr, w, h)
            cr.set_source(g)
            cr.fill()
            cr.arc(w * 0.35, h * 0.3, w * 0.22, 0, 2 * math.pi)
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.95 * op)
            cr.fill()
            cr.restore()
        cr.restore()

    WDRIP_X = [14, 33, 52, 71, 88]

    def fx_waterdrip(el, cr):
        # CSS .wdrip: 4px wide, wdrip 2.4s ease-in infinite, delay i*.45s: top -2px ->
        # 100%, height 0 -> 15px (50%) -> 7px, opacity 0 -> .9 (10%) -> 0; color
        # .25 -> .85, a light left edge, glow 5px.
        wc = fxcol or WATER
        w = 4.0 * S
        cr.save()
        clip_card(cr)
        for i, lx in enumerate(WDRIP_X):
            p = prog(el, 2400, i * 450, infinite=True, fill=False)
            if p is None:
                continue
            op = kf(p, [(0, 0.0), (0.1, 0.9), (1, 0.0)], EASE_IN)
            h = kf(p, [(0, 0.0), (0.5, 15.0), (1, 7.0)], EASE_IN) * S
            if op <= 0.01 or h <= 0.3:
                continue
            top = kf(p, [(0, -2.0 * S), (1, float(card_h))], EASE_IN)
            x = lx / 100.0 * card_w

            def shape(c, ww=w, hh=h):
                c.move_to(0, 0)
                c.line_to(ww, 0)
                c.line_to(ww, max(0.0, hh - hh * 0.6))
                c.curve_to(ww, hh, 0, hh, 0, max(0.0, hh - hh * 0.6))
                c.close_path()
            cr.save()
            cr.translate(x, top)
            glow = soft(("wdrip", wc, round(h, 1)), 2.5 * S, w, h,
                        lambda c: (shape(c), c.set_source_rgb(*wc), c.fill()))
            paint_soft(cr, glow, 0.5 * op)
            g = cairo.LinearGradient(0, 0, 0, h)
            g.add_color_stop_rgba(0.0, wc[0], wc[1], wc[2], 0.25 * op)
            g.add_color_stop_rgba(1.0, wc[0], wc[1], wc[2], 0.85 * op)
            shape(cr)
            cr.set_source(g)
            cr.fill()
            cr.rectangle(0, 0, 1.0 * S, max(0.0, h - h * 0.6))
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.55 * op)
            cr.fill()
            cr.restore()
        cr.restore()

    def draw_card(cr, el):
        """Card + every effect at time el, in the CSS paint order."""
        fx_card_glow(el, cr)                          # .card box-shadow (outside)
        popping = stamp_active(el)
        cr.set_source_surface(card_noicon if popping else card0, 0, 0)
        cr.paint()
        if "accentbar" in fxset:                      # .card::before (z auto)
            if ambient in ("flow", "flow-pulse"):
                fx_bar(el, cr, "flow")
            if ambient in ("pulse", "flow-pulse"):
                fx_bar(el, cr, "pulse")
                if icon_surf is not None and not popping:   # the icon paints above the glow
                    ix, iy, _isz = icon_box
                    cr.set_source_surface(icon_surf, ix, iy)
                    cr.paint()
            if ambient == "hue":
                fx_bar(el, cr, "hue")
            if ambient == "breathe":
                fx_bar(el, cr, "breathe")
        if "stamp" in fxset:                          # .icwrap (z auto)
            fx_stamp(el, cr)
        if "shockwave" in fxset:
            fx_shockwave(el, cr)
        if "border" in fxset:                         # .brd (z 2)
            fx_border(el, cr)
        if "comet" in fxset and not acc_top:          # z 3, DOM order
            fx_comet(el, cr)
        if "glint" in fxset:
            fx_glint(el, cr)
        if "blooddrip" in fxset:
            fx_blooddrip(el, cr)
        if "waterdrip" in fxset:
            fx_waterdrip(el, cr)
        if rare:                                      # .card::after (z 3, last child)
            fx_shimmer(el, cr)
        if "flash" in fxset:                          # z 4, DOM order
            fx_flash(el, cr)
        if "sparkles" in fxset:
            fx_sparkles(el, cr)
        elif "stars" in fxset:
            fx_stars(el, cr)
        elif "confetti" in fxset:
            fx_confetti(el, cr)
        elif "bloodrain" in fxset:
            fx_bloodrain(el, cr)
        elif "waterrain" in fxset:
            fx_waterrain(el, cr)
        if "edgerainbow" in fxset:                    # .edgefx (outside the card, z 5)
            fx_edgerainbow(el, cr)
        elif "edgepulse" in fxset:
            fx_edgepulse(el, cr)
        elif "glowline" in fxset:
            fx_glowline(el, cr)


    GROUP_M = max(110.0, 90.0 * S)                    # room for outer glows

    glass = bool(flags.get("glass"))
    # Alpha above this makes gamescope blur the game behind the pixel (its
    # conditional blur triggers at 5% coverage); stay just under it outside the card.
    LIGHT_A = 11
    LIGHT_TABLE = bytes(min(i, LIGHT_A) for i in range(256))

    light = {"surf": None, "m": 0}
    LIGHT_K = 0.5                                     # the outer glow is soft: half res

    def light_outer(el):
        """The card + effects at half resolution with EVERY alpha cut under
        gamescope's blur threshold, i.e. pure (premultiplied) light. Painted only
        OUTSIDE the card: gamescope blends overlays as colour + game * (1 - alpha),
        so the outer glow still adds its light over the game, but only the card
        itself is opaque enough to get the frosted blur behind it. Half resolution
        and one byte-translate keep it cheap; the card itself is drawn normally."""
        if light["surf"] is None:
            m = int(math.ceil(GROUP_M))
            sw = int(math.ceil((card_w + 2 * m) * LIGHT_K)) + 1
            sh = int(math.ceil((card_h + 2 * m) * LIGHT_K)) + 1
            light.update(surf=cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh), m=m)
        surf, m = light["surf"], light["m"]
        c2 = cairo.Context(surf)
        c2.set_operator(cairo.OPERATOR_CLEAR)
        c2.paint()
        c2.set_operator(cairo.OPERATOR_OVER)
        c2.scale(LIGHT_K, LIGHT_K)
        c2.translate(m, m)
        draw_card(c2, el)
        surf.flush()
        mv = surf.get_data()
        buf = bytearray(mv)
        buf[3::4] = buf[3::4].translate(LIGHT_TABLE)
        mv[:] = buf
        surf.mark_dirty()
        pat = cairo.SurfacePattern(surf)
        pat.set_filter(cairo.FILTER_BILINEAR)
        pat.set_matrix(cairo.Matrix(xx=LIGHT_K, yy=LIGHT_K, x0=m * LIGHT_K, y0=m * LIGHT_K))
        return pat

    def render_at(cr, el, ox, oy):
        """Draw the card + every effect at time el (ms), card top-left at (ox, oy).
        Shared by the live window and the --dump-dir harness, so a dumped frame is
        exactly what shows over the game. Card and effects form ONE group that takes
        the entrance/exit transform + opacity, like the CSS .card subtree."""
        op, tx, ty, sc, rx, br = card_state(el)
        if op <= 0.0:
            return
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.save()
        cr.translate(ox + tx, oy + ty)
        lcx, lcy = card_w / 2.0, card_h / 2.0
        if sc != 1.0:                                 # scale around the card centre
            cr.translate(lcx, lcy)
            cr.scale(sc, sc)
            cr.translate(-lcx, -lcy)
        cr.rectangle(-GROUP_M, -GROUP_M, card_w + 2 * GROUP_M, card_h + 2 * GROUP_M)
        cr.clip()
        outer = None
        if glass:
            # The card itself, drawn as usual but only inside its shape ...
            cr.save()
            _rrect_path(cr, 0, 0, card_w, card_h, disp_radius)
            cr.clip()
            cr.push_group()
            draw_card(cr, el)
            grp = cr.pop_group()
            cr.restore()
            # ... and everything outside it as pure light (see light_outer).
            if abs(rx) < 0.05:
                outer = light_outer(el)
        else:
            cr.push_group()
            draw_card(cr, el)
            grp = cr.pop_group()

        def paint_group(alpha, operator):
            cr.set_operator(operator)
            if outer is not None:
                cr.save()
                cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
                cr.rectangle(-GROUP_M, -GROUP_M, card_w + 2 * GROUP_M, card_h + 2 * GROUP_M)
                _rrect_path(cr, 0, 0, card_w, card_h, disp_radius)
                cr.clip()
                cr.set_source(outer)
                cr.paint_with_alpha(alpha)
                cr.restore()
            if abs(rx) < 0.05:
                cr.set_source(grp)
                cr.paint_with_alpha(alpha)
                return
            # CSS perspective(600px) rotateX(rx) about the card centre: a row at
            # height y moves to y*cos / (1 - y*sin/d) and widens by 1 / (1 - y*sin/d).
            # Paint the group in thin horizontal bands, each with its own scale, which
            # reproduces the trapezoid (true perspective, not a flat squash).
            a = math.radians(rx)
            co, si = math.cos(a), math.sin(a)
            d = 600.0 * S
            band = 2.0
            y = -GROUP_M
            while y < card_h + GROUP_M:
                yc = y + band / 2.0 - lcy
                den = 1.0 - (yc * si) / d
                if den > 0.05:
                    k = 1.0 / den
                    cr.save()
                    cr.translate(lcx, lcy + yc * co * k)
                    cr.scale(k, max(0.001, co * k))
                    cr.translate(-lcx, -(lcy + yc))
                    cr.rectangle(-GROUP_M, y - 0.6, card_w + 2 * GROUP_M, band + 1.2)
                    cr.clip()
                    cr.set_source(grp)
                    cr.paint_with_alpha(alpha)
                    cr.restore()
                y += band

        paint_group(op * card_opacity, cairo.OPERATOR_OVER)
        if br > 0.002:                                # glow-in: CSS brightness(1 + br)
            paint_group(min(1.0, op * card_opacity * br), cairo.OPERATOR_ADD)
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.restore()

    return types.SimpleNamespace(
        card_w=card_w, card_h=card_h, margin=margin, ui_k=ui_k, S=S, group_m=GROUP_M,
        render_at=render_at, tm=tm, exit_ms=exit_ms, dur_ms=float(a.dur_ms),
        glass=glass)


def read_spec(path):
    """One card of a live stack, as written by the backend (<id>.json)."""
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    return types.SimpleNamespace(
        id=str(d.get("id", "")), png=str(d["png"]), anchor=str(d.get("anchor", "")),
        w=int(d.get("w", 0)), h=int(d.get("h", 0)), dur_ms=int(d.get("dur_ms", 5000)),
        anim=str(d.get("anim", "slide")), auto_scale=int(bool(d.get("auto_scale", 0))),
        margin=int(d.get("margin", 28)),
        offset_x=int(d.get("offset_x", 0)), offset_y=int(d.get("offset_y", 0)),
        stack_dir=str(d.get("stack_dir", "auto")))


def main():
    args = parse_args()
    log("start png=%s stack=%s anchor=%s wh=%dx%d dur=%d"
        % (args.png, args.stack, args.anchor, args.w, args.h, args.dur_ms))
    Gtk.init(None)
    log("gtk init ok")

    # Test harness: mirror one window's used region to a PNG and exit.
    if args.mirror_test:
        m = OverlayMirror(0, int(args.mirror_test, 16))
        t0 = time.monotonic()
        m.refresh(True)
        t1 = time.monotonic()
        m.refresh(False)
        t2 = time.monotonic()
        line = ("mirror-test xid=%s geom=%s alpha=%.2f bbox=%s full=%.1fms region=%.1fms"
                % (hex(m.xid), m.geom, m.alpha, m.bbox, (t1 - t0) * 1000, (t2 - t1) * 1000))
        log(line)
        print(line)
        if m.surface is not None and args.dump_dir:
            os.makedirs(args.dump_dir, exist_ok=True)
            m.surface.write_to_png(os.path.join(args.dump_dir, "mirror.png"))
        return

    # Real output size. w/h/margin arrive sized for the Deck's 1280x800; on a dock or
    # a TV (--auto-scale) each card scales by the actual resolution.
    try:
        _scr = Gdk.Screen.get_default()
        _dsw, _dsh = _scr.get_width(), _scr.get_height()
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        _dsw, _dsh = 1280, 800
    screen_w = args.screen_w or _dsw or 1280
    screen_h = args.screen_h or _dsh or 800

    def args_spec():
        return types.SimpleNamespace(
            id="", png=args.png, anchor=args.anchor, w=args.w, h=args.h, dur_ms=args.dur_ms,
            anim=args.anim, auto_scale=args.auto_scale, margin=args.margin,
            offset_x=args.offset_x, offset_y=args.offset_y)

    # Test harness: render frames at the given times through the SAME render_at the
    # live window uses, write them as PNGs and exit without ever showing a window.
    if args.dump_dir:
        c = load_card(args_spec(), screen_w, screen_h)
        margin_px = int(c.group_m)
        times = [float(t) for t in (args.dump_times or "300,800,1500").split(",") if t.strip()]
        os.makedirs(args.dump_dir, exist_ok=True)
        for t in times:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32,
                                      int(c.card_w + 2 * margin_px), int(c.card_h + 2 * margin_px))
            c.render_at(cairo.Context(surf), t, margin_px, margin_px)
            surf.write_to_png(os.path.join(args.dump_dir, "f_%05d.png" % int(t)))
        log("dumped %d frames to %s" % (len(times), args.dump_dir))
        return

    # --- the cards on screen ---------------------------------------------------------
    # One card (the default: this process lives for one toast), or a live stack
    # (--stack DIR): the backend drops more cards into DIR while we run and they are
    # shown one below the other (one above the other for bottom positions). gamescope
    # composites a single external-overlay window, so every card shares this one.
    state = {"anchor": args.anchor, "dir": "auto", "done": False, "idle_since": None}
    cards = []                                    # in arrival order

    def add_card(spec):
        c = load_card(spec, screen_w, screen_h)
        if not cards:                             # the first card sets up the stack
            if spec.anchor:
                state["anchor"] = spec.anchor
            state["dir"] = getattr(spec, "stack_dir", "auto")
        cards.append({"id": spec.id, "c": c, "start": time.monotonic(), "y": None, "gone": False,
                      # the user's nudge from the anchor, scaled like the card
                      "ox": getattr(spec, "offset_x", 0) * c.ui_k,
                      "oy": getattr(spec, "offset_y", 0) * c.ui_k})
        log("card %s %dx%d dur=%d (on screen: %d)" % (spec.id or "-", c.card_w, c.card_h, spec.dur_ms, len(cards)))

    def card_el(e, now=None):
        return ((now if now is not None else time.monotonic()) - e["start"]) * 1000.0

    def take_specs():
        """Load every card the backend dropped since the last look, and apply dismiss
        requests. A spec file is removed once read: that is the backend's receipt."""
        if not args.stack:
            return
        try:
            names = sorted(os.listdir(args.stack))
        except OSError:
            return
        for name in names:
            path = os.path.join(args.stack, name)
            if name.endswith(".json"):
                spec = None
                try:
                    spec = read_spec(path)
                    add_card(spec)
                except Exception:  # noqa: BLE001  pylint: disable=broad-except
                    log("stack: bad card %s\n%s" % (name, traceback.format_exc()))
                for p in (path, spec.png if spec is not None else ""):
                    try:
                        if p:
                            os.remove(p)
                    except OSError:
                        pass
            elif name.endswith(".dismiss"):
                cid = name[:-len(".dismiss")]
                now = time.monotonic()
                for e in cards:
                    if e["id"] == cid and not e["gone"]:
                        el = card_el(e, now)
                        e["c"].tm["hold_end"] = min(e["c"].tm["hold_end"], el)
                try:
                    os.remove(path)
                except OSError:
                    pass

    try:
        if args.png:
            add_card(args_spec())
        take_specs()
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        log("cannot load card\n" + traceback.format_exc())
        sys.exit(2)
    if not cards:
        log("nothing to show")
        sys.exit(2)

    def gap_px():
        return 12.0 * (cards[0]["c"].ui_k if cards else 1.0)

    def stack_dir():
        d = state["dir"]
        if d in ("down", "up"):
            return d
        anchor = state["anchor"]
        if anchor == "center":
            return "center"
        return "up" if anchor.startswith("bottom") else "down"

    def targets():
        """Top-left of every card still on screen, in arrival order. The first card
        sits at the chosen position plus the user's offset; each next one goes below
        the previous (down) or above it (up); with the centre position and the
        automatic direction the stack stays centred. A stack that would leave the
        screen is moved back in as a whole, so cards never overlap."""
        live = [e for e in cards if not e["gone"]]
        if not live:
            return []
        anchor = state["anchor"]
        gap = gap_px()
        d = stack_dir()
        first = live[0]
        c0 = first["c"]
        _x0, y0 = anchor_xy(anchor, c0.margin, screen_w, screen_h, c0.card_w, c0.card_h)
        if d == "center":
            total = sum(e["c"].card_h for e in live) + gap * (len(live) - 1)
            y0 = (screen_h - total) / 2.0
        ys = [max(0.0, min(screen_h - c0.card_h, y0 + first["oy"]))]
        for prev, e in zip(live, live[1:]):
            if d == "up":
                ys.append(ys[-1] - gap - e["c"].card_h)
            else:
                ys.append(ys[-1] + prev["c"].card_h + gap)
        top = min(ys)
        bottom = max(y + e["c"].card_h for y, e in zip(ys, live))
        shift = 0.0
        if bottom > screen_h:
            shift = screen_h - bottom
        if top + shift < 0:
            shift = -top
        out = []
        for e, y in zip(live, ys):
            c = e["c"]
            x, _y = anchor_xy(anchor, c.margin, screen_w, screen_h, c.card_w, c.card_h)
            x = max(0.0, min(screen_w - c.card_w, x + e["ox"]))
            out.append((e, x, y + shift))
        return out

    def settle(now, dt):
        """Retire finished cards and glide the others to their places."""
        for e in cards:
            if not e["gone"]:
                c = e["c"]
                if card_el(e, now) >= c.tm["hold_end"] + c.exit_ms:
                    e["gone"] = True
        cards[:] = [e for e in cards if not e["gone"]]
        k = 1.0 - math.exp(-dt / 0.085)              # ~85 ms time constant
        for e, x, y in targets():
            e["x"] = x
            if e["y"] is None:
                e["y"] = float(y)                     # a new card enters in place
            else:
                e["y"] += (y - e["y"]) * k
                if abs(y - e["y"]) < 0.5:
                    e["y"] = float(y)

    settle(time.monotonic(), 1.0)

    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_decorated(False)
    win.set_resizable(False)
    win.set_accept_focus(False)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_app_paintable(True)
    win.set_keep_above(True)

    screen = win.get_screen()
    visual = screen.get_rgba_visual()
    log("rgba_visual=%s" % (visual is not None))
    if visual is not None:
        win.set_visual(visual)
    win.set_default_size(screen_w, screen_h)
    log("screen=%dx%d anchor=%s" % (screen_w, screen_h, state["anchor"]))

    mirror = {"m": None}

    def on_draw(_widget, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)        # clear to transparent
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        if mirror["m"] is not None:                   # the overlay we displaced, beneath the cards
            mirror["m"].paint(cr)
        now = time.monotonic()
        for e in cards:
            if e["y"] is not None:
                e["c"].render_at(cr, card_el(e, now), e["x"], e["y"])
        return False

    win.connect("draw", on_draw)
    win.connect("destroy", Gtk.main_quit)

    win.realize()
    xid = win.get_window().get_xid()
    log("realized xid=%s" % hex(xid))
    set_overlay_atom(xid)

    win.move(0, 0)
    win.show_all()
    win.move(0, 0)
    set_overlay_atom(xid)
    log("shown + atom set")

    try:
        win.get_window().input_shape_combine_region(cairo.Region(), 0, 0)
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        pass

    # Only the cards' region changes between frames (cards + outer glow + the room the
    # entrance/exit slides through), so invalidate just that instead of the whole
    # full-screen window: far fewer pixels to clear and repaint ~30x a second. The
    # previous frame's region is included, so a card that moved or left is cleared.
    region = {"last": None, "t": time.monotonic()}

    def cards_box():
        box = None
        for e in cards:
            if e["y"] is None:
                continue
            c = e["c"]
            pad = c.group_m + 80 * c.S
            r = (e["x"] - pad, e["y"] - pad, e["x"] + c.card_w + pad, e["y"] + c.card_h + pad)
            box = r if box is None else (min(box[0], r[0]), min(box[1], r[1]),
                                         max(box[2], r[2]), max(box[3], r[3]))
        return box


    blur = GameBlur()

    def redraw():
        if state["done"]:
            return False
        now = time.monotonic()
        take_specs()
        settle(now, max(0.001, now - region["t"]))
        blur.want(any(e["c"].glass and not e["gone"] for e in cards))
        region["t"] = now
        box = cards_box()
        last = region["last"]
        if last is not None:
            box = last if box is None else (min(box[0], last[0]), min(box[1], last[1]),
                                            max(box[2], last[2]), max(box[3], last[3]))
        region["last"] = cards_box()
        if box is not None:
            x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
            win.queue_draw_area(x0, y0, int(box[2]) - x0 + 1, int(box[3]) - y0 + 1)
        if not cards:
            # One-card helper: done. Live stack: linger briefly for a next card (the
            # backend relaunches us anyway if a card arrives just as we leave).
            if not args.stack:
                finish()
                return False
            if state["idle_since"] is None:
                state["idle_since"] = now
            elif now - state["idle_since"] > 1.2:
                take_specs()
                if not cards:
                    finish()
                    return False
        else:
            state["idle_since"] = None
        return True

    # gamescope shows a single external overlay: while ours is up, mirror the one it
    # displaced (the FPS / performance overlay) so it does not blink out with each toast.
    ticks = {"n": 0}

    def refresh_mirror():
        m = mirror["m"]
        if m is None or state["done"]:
            return False
        ticks["n"] += 1
        area = m.refresh(ticks["n"] % 8 == 0)         # re-find its region about once a second
        if area:
            win.queue_draw_area(*area)
        return True

    if args.mirror:
        try:
            found = OverlayMirror(xid)
            if found.gwin is not None:
                mirror["m"] = found
                area = found.refresh(True)
                log("mirror: xid=%s geom=%s bbox=%s" % (hex(found.xid), found.geom, found.bbox))
                if area:
                    win.queue_draw_area(*area)
                GLib.timeout_add(125, refresh_mirror)
        except Exception:  # noqa: BLE001  pylint: disable=broad-except
            log("mirror: disabled\n" + traceback.format_exc())
            mirror["m"] = None

    def finish():
        if not state["done"]:
            state["done"] = True
            blur.want(False)
            win.destroy()
        return False

    def dismiss_now():
        # SIGUSR1 from the backend: more toasts are queued -> start the exit animation
        # right away instead of sitting out the full duration.
        now = time.monotonic()
        for e in cards:
            el = card_el(e, now)
            e["c"].tm["hold_end"] = min(e["c"].tm["hold_end"], el)
        return True

    try:
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, dismiss_now)
        # Stopped by the backend: still give the game's blur back.
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, finish)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, finish)
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        pass

    GLib.timeout_add(33, redraw)                 # ~30fps: keep presenting frames
    # Safety net: never outlive the longest card by much (a one-card helper ends with it).
    longest = max(e["c"].dur_ms for e in cards)
    if not args.stack:
        GLib.timeout_add(int(max(300, longest)) + 1500, finish)
    log("entering main loop")
    try:
        Gtk.main()
    finally:
        blur.want(False)
    log("main loop exited")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        log("FATAL\n" + traceback.format_exc())
        sys.exit(1)
