<div align="center">

# 🏆 Decky Trophy Toasts

**Big, animated achievement-unlock toasts for the Steam Deck** — its own window, over the game,
with themes, effects, and extra flair for rare achievements.

![version](https://img.shields.io/github/v/release/K1tsune12/decky-trophy-toasts?color=orange&label=release)
![license](https://img.shields.io/badge/license-BSD--3--Clause-blue)
![platform](https://img.shields.io/badge/platform-Steam%20Deck%20%7C%20Big%20Picture-5c5c8a)

</div>

---

When you unlock an achievement, this shows its **own custom toast** — the achievement's icon, its
name, and how rare it is — and plays your chosen sound. Common and rare unlocks can look *and* sound
completely different. 🦊

## ✨ Features

- 🪟 **Its own toast window** — not Steam's tiny notification. A custom, composited window that can be
  big, positioned anywhere, animated, and themed — appearing **over the game** in Game Mode.
- 🎛️ **Studio with live preview** — a full settings page (open it from the panel or the ⚙️ icon next to
  the name) that **previews the toast as you tweak it**. Split into a **Visual** tab (per-tier look) and a
  **General** tab (shared settings), with a pinned preview and a **Replay** (with optional sound).
- 🎁 **Presets** — ready-made looks applied in one tap: hand-tuned combos (*Kitsune*, *Clean & Subtle*,
  *Big Party*, *Neon Arcade*, *Vampyr*, *Halloween*, *Ghost*, *Toxic*, *Frostbite*, *Royal Splash*) **plus one per
  theme**. Save your own (per tier or both), with their sound, **edit them in place**, and **export / import**
  them as a file.
- 💎 **Rarity aware** — uses Steam's public global unlock %. An achievement is *rare* below a threshold
  you set (default **10%**, Steam's own cutoff). Rare toasts get a gold accent, a **RARE** badge, a
  gold icon frame and a shimmer.
- 🎨 **Deeply customizable** — **15 themes**, **4 layouts**, **9 entrance effects**, **6 screen positions** plus a **custom** one,
  accent color, **grouped effects** (one outline + one particle style + free "flair"), and an
  **effect color** for the flash and particles — all set **separately for common and rare** unlocks.
  Particles (confetti, blood rain, water spray) keep going for the whole toast.
- 🔤 **Fonts** — pick a font per tier: system stacks plus display fonts (Orbitron, Russo One, Audiowide,
  Press Start 2P, Cinzel, Nunito, Teko).
- 🎮 **Per-game presets** — give specific games their own look *and sound*; every other game uses the
  **default preset** you pick.
- 🧊 **Frosted glass over the game** — with *Glass* on, gamescope blurs the game behind the card (and a
  small, steady margin around it) while the toast is up, so the glow keeps its full size without the
  blur flickering along with it. Most visible with a lower background opacity.
- 📏 **Size & screens** — width and height (0 = fits the text; taller centers the text and grows the
  icon), a size control for the over-game toast, and automatic scaling by the real
  output resolution so it keeps the same relative size on a dock or a TV.
- 💬 **Description (optional)** — show the achievement's description under its name (up to 4 lines);
  the icon grows with it and stays square.
- 🔊 **Sounds** — separate, configurable sounds for common and rare (bundled sounds or your own files),
  with per-sound and master volume. If our sound cannot play (file missing or unreadable, or no sound
  set for that look), the usual achievement sound plays instead of silence.
- 🔕 **Replaces Steam's popup** — optionally hides Steam's small achievement toast and native sound so
  only this one shows. No doubled popup or sound. If the over-game overlay can't run on a system,
  Steam's own toast is left on, so an unlock is never missed.
- 📝 **Full name, always** — long names wrap to as many lines as needed; the toast sizes to fit.
  Adjustable on-screen duration; a toast never leaves before its sound has finished.
- 🧱 **Several unlocks at once** — **stacked** on screen together (below or above the previous one, or
  automatic by position) without ever covering each other, or **one at a time** in the same spot. Up to
  3 on screen at once (you pick); the rest wait and show as the next group once the screen is clear.
  Each toast of a burst lasts the seconds you pick, the last one too, but never ends before its sound.
- 🌍 **Languages** — English and Brazilian Portuguese, following the system language by default.

> ℹ️ **Works offline.** The display fonts ship inside the plugin (SIL OFL, see `assets/fonts/OFL.txt`) —
> nothing is requested from the network. Achievement rarity and icons are cached on disk the first
> time a game runs online, so later offline unlocks still show the real icon and rarity. Your
> settings and presets are also backed up on disk and restored if Steam's web cache is cleared.

## 🎨 Themes

Kitsune Glass · Kitsune Gold · Emerald Hero · Platinum Trophy · Arcade Neon · Royal Violet ·
Crimson Ember · Vampyr · Halloween · Ghost · Toxic · Frostbite · Royal Splash · Minimal · Retro Pixel

> All themes are original — no game logos or artwork are included.

## 📦 Install

1. Download `decky-trophy-toasts.zip` from the [latest release](https://github.com/K1tsune12/decky-trophy-toasts/releases/latest).
2. In the **Decky** menu, enable **Developer mode** (Settings → General).
3. **Install plugin from zip** → pick the downloaded file.
4. Open the plugin from the Decky menu to configure it. 🎉

## 🧩 Works great with the other Kitsune plugins

- 🔔 **Decky Sound Toasts** — per-category notification sounds. Fully independent; while this plugin
  plays its own achievement sound, Sound Toasts skips its achievement sound, so they never double up.
  If our sound fails, Sound Toasts' achievement sound plays instead.
- 📍 **Decky Position Toasts** — moves/animates Steam's *other* notification toasts. It doesn't touch
  this one (separate window), so the two never interfere.

Each plugin works on its own — install only the ones you want.

## 📄 License

BSD-3-Clause.
