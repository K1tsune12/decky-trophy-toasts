// Shows the toast card OVER the running game. A popup created inside Steam only
// shows with the Steam overlay open, so instead we rasterize the card to a PNG
// and hand it to a companion GTK process (assets/overlay_helper.py) that
// composites it above the game via gamescope's GAMESCOPE_EXTERNAL_OVERLAY (the
// FPS-counter layer). See the overgame-overlay memory / overlay_helper.py.
//
// The card is rasterized ONCE as a STATIC image (the browser's own renderer via an
// SVG <foreignObject>, so gradients, ::before/::after, inline SVG and web fonts
// render faithfully). Motion-only effects (particles, shimmer, comet) are left out
// of the image and ANIMATED by the helper in cairo at ~30fps — smooth and cheap,
// instead of a heavy multi-frame flipbook that the Deck can't render reliably.

import { call } from '@decky/api';

import { ensureFont, iconDataUri } from './offline';
import { getSettings } from './settings';
import { defaultAmbient, defaultFx, getFont, getTheme, resolveAccent, resolveFontStack, resolveFxColor } from './themes';
import { ToastData, ToastOptions, iconFitFloor, iconFitMax, iconFitRange, renderCaptureParts } from './toastWindow';

// Rasterization oversampling (crisp when enlarged): 2x on the Deck's own screen, 3x
// when the output is big (dock / TV) and the card gets scaled up by the helper.
let renderScale = 2;
let displayK = 1;              // real output size relative to 1280x800

/** Read the real output resolution (cheap; called at load and when a game starts). */
export async function refreshDisplay(): Promise<void> {
  try {
    const d: any = await call('display_info');
    if (d && d.w > 0 && d.h > 0) {
      displayK = Math.min(d.w / 1280, d.h / 800);
      renderScale = displayK > 1.6 ? 3 : 2;
    }
  } catch { /* keep defaults */ }
}

// Overlay health: Steam's own achievement toast is only hidden while our overlay can
// actually show (helper present + GTK usable + last toast came up), so an unlock is
// never left with no notification at all.
let overlayHealthy = true;
export function isOverlayHealthy(): boolean {
  return overlayHealthy;
}
export async function checkOverlay(): Promise<boolean> {
  try {
    const r: any = await call('overlay_check');
    overlayHealthy = !!(r && r.ok);
    if (!overlayHealthy) console.warn('[trophy-toasts] overlay unavailable:', r && r.error);
  } catch {
    overlayHealthy = false;
  }
  return overlayHealthy;
}

// The card PNG carries the FULL effect config to the helper in a few extra bottom
// rows, so the helper can animate exactly the effects you selected (any of them),
// with no backend changes. Order/geometry must match overlay_helper.py.
const FLAG_ROWS = 4;
const FLAG_BLOCK = 6;
// One block per effect id, then one per ambient id, in this exact order.
const FX_IDS = [
  'border', 'glowline', 'edgepulse', 'edgerainbow',       // outline
  'sparkles', 'stars', 'confetti',                        // particles
  'accentbar', 'comet', 'stamp', 'glint', 'shockwave', 'flash', 'blooddrip', // flair
  'bloodrain', // particles (confetti-style blood drops) — kept last to preserve encoding
  'waterdrip', 'waterrain', // flair + particles (water); appended, same reason
];
const AMB_IDS = ['flow', 'hue', 'pulse', 'flow-pulse', 'breathe'];
// Entrance animations, in the exact order of ANIMATIONS in themes.ts. The chosen
// one's index is encoded into the PNG so the helper plays the matching entrance.
const ANIM_IDS = [
  'slide-down', 'slide-up', 'slide-left', 'slide-right',
  'fade', 'pop', 'bounce', 'flip', 'glow-in',
];

interface IconBox { x: number; y: number; sz: number; }

/** '#rrggbb' -> [r,g,b] 0..255 (falls back to gold). */
function hexRgb(hex: string): [number, number, number] {
  const m = /^#?([0-9a-fA-F]{6})$/.exec(String(hex || '').trim());
  if (!m) return [255, 207, 107];
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** Paint the full effect-config flags into the card PNG's extra bottom rows. */
function encodeFlags(
  ctx: CanvasRenderingContext2D, cw: number, ch: number, opts: ToastOptions, icon: IconBox,
  layers: boolean, scale: number,
): void {
  // Resolve exactly like the CSS does (buildParts): '' ambient = the theme's default
  // ambient, missing fx = the theme defaults. Encoding the raw '' made the overlay
  // drop the bar animation whenever the picker was on "Default".
  const theme = getTheme(opts.themeId);
  const fx = new Set(Array.isArray(opts.fx) ? opts.fx : defaultFx(theme.id, !!opts.rare));
  const amb = opts.ambient || defaultAmbient(theme.id);
  const blocks = [
    true,                               // 0: magic marker
    ...FX_IDS.map((id) => fx.has(id)),  // 1..13: effects
    ...AMB_IDS.map((id) => amb === id), // 14..18: ambient (single-select)
  ];
  void cw;
  blocks.forEach((on, i) => {
    ctx.fillStyle = on ? '#ffffff' : '#000000';
    ctx.fillRect(i * FLAG_BLOCK, ch, FLAG_BLOCK, FLAG_ROWS);
  });
  const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
  // Both accent-gradient stops, so helper effects use the theme's exact colours
  // (never guessed) and can match the richer deep tone the rest of the card uses.
  const [accA, accB] = resolveAccent(getTheme(opts.themeId), opts.accentId);
  const [ar, ag, ab] = hexRgb(accA);
  const [br, bgc, bb] = hexRgb(accB || accA);
  // The user's "effect color" override (sparkles/stars/confetti/flash). '' = each
  // effect's own default; (0,0,0) tells the helper "unset, use defaults".
  const fxHex = resolveFxColor(opts.fxColor || '');
  const [fr, fg, fb] = fxHex ? hexRgb(fxHex) : [0, 0, 0];
  // The theme's glow colour (the CSS bar pulse / card glow use it; '' = white 0.4).
  // alpha 0 = the theme has no glow (no card box-shadow; the bar pulse uses white .4).
  const gm = theme.glow ? /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+))?\s*\)/.exec(theme.glow) : null;
  const [gr, gg, gb, ga] = gm ? [+gm[1], +gm[2], +gm[3], gm[4] != null ? +gm[4] : 1] : [255, 255, 255, 0];
  // Numeric blocks (red channel, CSS px): radius, icon x/y/size, anim, accent, fx.
  const nums = [
    Math.min(40, Math.round(getTheme(opts.themeId).radius)), // 19: corner radius
    icon.x, icon.y, icon.sz,                                 // 20,21,22: icon box
    Math.max(0, ANIM_IDS.indexOf(opts.animId)),              // 23: entrance anim
    ar, ag, ab,                                              // 24,25,26: accent A rgb
    fr, fg, fb,                                              // 27,28,29: fx color rgb
    br, bgc, bb,                                             // 30,31,32: accent B rgb
    Math.round(typeof opts.cardOpacity === 'number' ? opts.cardOpacity : 100), // 33: card opacity
    gr, gg, gb, Math.round(ga * 100),                        // 34..37: theme glow rgb + alpha%
    opts.layout === 'centered' ? 1 : 0,                      // 38: accent bar on TOP (no comet)
    opts.rare ? 1 : 0,                                       // 39: rare (shimmer + glow pulse)
    layers ? 1 : 0,                                          // 40: sheet = card / no-icon / icon
    scale,                                                   // 41: render scale (sheet px per CSS px)
    opts.glass !== false && theme.blur > 0 ? 1 : 0,          // 42: glass (gamescope blurs the game behind)
  ];
  nums.forEach((val, j) => {
    ctx.fillStyle = `rgb(${clamp(val)},0,0)`;
    ctx.fillRect((blocks.length + j) * FLAG_BLOCK, ch, FLAG_BLOCK, FLAG_ROWS);
  });
}

// Over-game card size on a 1280x800 screen: CSS px * BASE_SCALE * the user's size %.
// (The helper then scales by the real output resolution and makes sure it fits.)
const SCREEN_W = 1280;
const BASE_SCALE = 1.356;   // a 500px-wide toast (472px card) shows 640px wide
const MAX_FRACTION = 0.94;

let rendering = false;         // guard: renders are heavy; never run two at once

function svgToImage(svg: string): Promise<HTMLImageElement> {
  const url = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  return new Promise((resolve, reject) => {
    const img = new Image();
    const timer = setTimeout(() => reject(new Error('svg image timeout')), 8000);
    img.onload = () => { clearTimeout(timer); resolve(img); };
    img.onerror = () => { clearTimeout(timer); reject(new Error('svg image load failed')); };
    img.src = url;
  });
}

interface Card { png: string; w: number; h: number; }

async function renderCard(data: ToastData, opts: ToastOptions): Promise<Card | null> {
  if (rendering) {
    console.warn('[trophy-toasts] render already in progress, skipping');
    return null;
  }
  rendering = true;
  try {
    return await renderCardInner(data, opts);
  } finally {
    rendering = false;
  }
}

async function renderCardInner(data: ToastData, opts: ToastOptions): Promise<Card | null> {
  // Icon + font come from the plugin's own caches/files (memory -> disk -> network),
  // so the card is complete offline. Both in parallel.
  let d = data;
  const [icon] = await Promise.all([
    data.icon ? iconDataUri(data.icon) : Promise.resolve(undefined),
    ensureFont(opts.font),
  ]);
  if (data.icon) d = { ...data, icon };

  const { fontImp, style, body } = renderCaptureParts(d, opts); // opaque + static

  const host = document.createElement('div');
  host.style.cssText =
    `position:fixed;left:-10000px;top:0;width:${Math.round(opts.width)}px;z-index:-1;pointer-events:none;`;
  host.innerHTML = `<style>${fontImp}${style}</style>${body}`;
  document.body.appendChild(host);

  try {
    // Force the chosen web font to fully load + DECODE before we measure or
    // rasterize. Otherwise the card is sized with a fallback AND the isolated SVG
    // <img> bakes the fallback (it paints before a not-yet-decoded font is ready).
    // Load the exact weights the card uses (eyebrow 700, name 800) so single-weight
    // fonts like "Press Start 2P" (400 only) still resolve.
    if (fontImp) {
      const fam = (getFont(opts.font || '')?.stack || '').split(',')[0].trim();
      if (fam) {
        try {
          await Promise.race([
            Promise.all(['400', '600', '700', '800'].map((wt) =>
              (document as any).fonts.load(`${wt} 24px ${fam}`))),
            new Promise((r) => setTimeout(r, 3000)),
          ]);
        } catch { /* ignore */ }
      }
    }
    try { await (document as any).fonts?.ready; } catch { /* ignore */ }
    await new Promise((r) => setTimeout(r, 60));
    const card = host.querySelector('#card') as HTMLElement | null;
    const cardwrap = host.querySelector('.cardwrap') as HTMLElement | null;
    if (!card || !cardwrap) return null;
    fitIcon(host, d, opts);
    const w = card.offsetWidth;
    const h = card.offsetHeight;
    if (!w || !h) return null;

    // Measure the icon box RELATIVE to the card via getBoundingClientRect (robust:
    // doesn't depend on which ancestor is the offsetParent). The helper uses this
    // for the icon pop (stamp) and the shockwave ring origin.
    const ic = (host.querySelector('.ic') || host.querySelector('.icwrap')) as HTMLElement | null;
    let iconBox: IconBox = { x: 0, y: 0, sz: 0 };
    if (ic) {
      const cr = card.getBoundingClientRect();
      const ir = ic.getBoundingClientRect();
      iconBox = {
        x: Math.round(ir.left - cr.left),
        y: Math.round(ir.top - cr.top),
        sz: Math.round(ir.width),
      };
    }

    // Lock the card to its measured size so the opaque background fills the whole
    // frame exactly (otherwise the isolated SVG render can come out a hair shorter,
    // leaving a transparent strip / the border line sitting outside the fill).
    card.style.width = `${w}px`;
    card.style.height = `${h}px`;
    cardwrap.style.width = `${w}px`;

    const inner = new XMLSerializer().serializeToString(cardwrap);
    // fontImp is already self-contained (@font-face with the bundled files inlined),
    // which is what the isolated SVG <img> needs — it can't load anything external.
    const fontBlock = fontImp;
    // The font-family lives on `.wrap` in buildParts, but we serialize `.cardwrap`
    // (its child) — so set the family on the SVG root here or the chosen font never
    // reaches the text. Single-quote the family names to stay valid in the attr.
    const fontStack = resolveFontStack(getTheme(opts.themeId), opts.font).replace(/"/g, "'");
    // With the icon "pop" (stamp) on, render THREE stacked variants in one pass: the
    // full card, the card without its icon, and the icon alone on transparent. The
    // helper then animates the icon exactly like the CSS (grow in from 0.4x + fade).
    const fxOn = Array.isArray(opts.fx) ? opts.fx : defaultFx(getTheme(opts.themeId).id, !!opts.rare);
    const layers = fxOn.includes('stamp') && iconBox.sz > 0;
    const variantCss = layers
      ? '.v-noicon .icwrap{visibility:hidden!important;}' +
        '.v-icon .card{background:transparent!important;box-shadow:none!important;-webkit-backdrop-filter:none!important;backdrop-filter:none!important;}' +
        '.v-icon .card::before,.v-icon .card::after{display:none!important;}' +
        '.v-icon .card>*:not(.icwrap){visibility:hidden!important;}'
      : '';
    const variant = (cls: string, y: number) =>
      `<foreignObject x="0" y="${y}" width="${w}" height="${h}">` +
      `<div xmlns="http://www.w3.org/1999/xhtml" class="${cls}" style="width:${w}px;height:${h}px;font-family:${fontStack};">${inner}</div>` +
      `</foreignObject>`;
    const count = layers ? 3 : 1;
    const svg =
      `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h * count}">` +
      `<style xmlns="http://www.w3.org/1999/xhtml">${fontBlock}${style}${variantCss}</style>` +
      variant('v-full', 0) + (layers ? variant('v-noicon', h) + variant('v-icon', h * 2) : '') +
      `</svg>`;

    const img = await svgToImage(svg);
    const scale = renderScale;
    const cw = Math.round(w * scale);
    const ch = Math.round(h * scale);
    const canvas = document.createElement('canvas');
    canvas.width = cw;
    canvas.height = ch * count + FLAG_ROWS;   // extra rows carry the effect config to the helper
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    ctx.save();
    ctx.scale(scale, scale);
    ctx.drawImage(img, 0, 0);
    ctx.restore();
    encodeFlags(ctx, cw, ch * count, opts, iconBox, layers, scale);
    return { png: canvas.toDataURL('image/png'), w, h };
  } catch (e) {
    console.error('[trophy-toasts] renderCard failed', e);
    return null;
  } finally {
    host.remove();
  }
}

/** With a description (row layouts) the icon stays square and as tall as the text
 *  block, like the toast window's own script does; set inline so it is part of the
 *  serialized card. A couple of passes: a bigger icon narrows the text. */
function fitIcon(host: HTMLElement, data: ToastData, opts: ToastOptions): void {
  const floor = iconFitFloor(opts.layout, opts.minHeight);
  const [min, base] = iconFitRange(opts.layout);
  // Same rule as the renderer: a Height below the natural size leaves the icon alone.
  if ((!(opts.showDescription && data.description) && !(floor > min)) || opts.layout === 'centered') return;
  const txt = host.querySelector('.txt') as HTMLElement | null;
  if (!txt) return;
  const max = Math.max(base, iconFitMax(min, floor));
  let last = 0;
  for (let i = 0; i < 4; i++) {
    const h = Math.round(Math.max(min, Math.min(max, Math.max(txt.offsetHeight, floor))));
    if (Math.abs(h - last) < 2) break;
    last = h;
    host.querySelectorAll('.ic').forEach((el) => {
      const e = el as HTMLElement;
      e.style.setProperty('width', `${h}px`, 'important');
      e.style.setProperty('height', `${h}px`, 'important');
      if (e.classList.contains('ph')) e.style.setProperty('font-size', `${Math.round(h * 0.58)}px`, 'important');
    });
  }
}

const ANCHORS = new Set([
  'top-left', 'top-center', 'top-right',
  'bottom-left', 'bottom-center', 'bottom-right', 'center',
]);

/** A valid offset in 1280x800 px (anything else = 0). */
function offsetOf(v: unknown): number {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(-1280, Math.min(1280, Math.round(n))) : 0;
}

/** Where a toast goes: the Custom position starts from the center of the screen
 *  and is moved by the offsets; the fixed positions ignore the offsets. Also which
 *  way a stack grows (automatic: away from the screen edge it sits at). */
function placeOf(opts: ToastOptions): { anchor: string; ox: number; oy: number; dir: 'down' | 'up' | 'center' } {
  if (opts.position === 'custom') {
    const oy = offsetOf(opts.offsetY);
    const dir = opts.stackDir === 'down' || opts.stackDir === 'up' ? opts.stackDir : oy > 0 ? 'up' : 'down';
    return { anchor: 'center', ox: offsetOf(opts.offsetX), oy, dir };
  }
  const anchor = ANCHORS.has(opts.position) ? opts.position : 'top-center';
  return { anchor, ox: 0, oy: 0, dir: stackDirOf(opts) };
}

function animFor(animId: string): 'slide' | 'fade' {
  return animId === 'fade' || animId === 'glow-in' ? 'fade' : 'slide';
}

function displaySize(w: number, h: number, scalePct?: number): { w: number; h: number } {
  const pct = Math.max(40, Math.min(250, typeof scalePct === 'number' ? scalePct : 100)) / 100;
  const dispW = Math.min(Math.round(w * BASE_SCALE * pct), Math.round(SCREEN_W * MAX_FRACTION));
  const s = dispW / w;
  return { w: dispW, h: Math.round(h * s) };
}

/** Show one card over the game. Returns how long from now until it is on screen, or
 *  null when it could not be shown. */
async function pushOverlay(card: Card, opts: ToastOptions): Promise<number | null> {
  const pl = placeOf(opts);
  const size = displaySize(card.w, card.h, opts.overlayScale);
  const res: any = await call(
    'show_overlay', card.png, pl.anchor, 28,
    size.w, size.h, Math.max(2000, opts.durationMs), animFor(opts.animId),
    opts.autoDisplayScale !== false, pl.ox, pl.oy,
  );
  if (res && res.ok === false) {
    console.error('[trophy-toasts] show_overlay backend error', res.error);
    return null;
  }
  return res?.up ? UP_MS : HELPER_STARTUP_MS;
}

// --- Queue: multiple unlocks show one after another, in order ---------------
interface QueueItem { data: ToastData; opts: ToastOptions; onFail?: () => void; }
const queue: QueueItem[] = [];
let processing = false;
// The toast on screen right now: when it came up, when it should leave, and the
// earliest it may leave (its sound has finished).
let current: { shownAt: number; endAt: number; minEnd: number; onShow?: () => void } | null = null;
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
const dlog = (msg: string) => { if (getSettings().debug) console.log(`[trophy-toasts] ${msg}`); };
const EXIT_MS = 340;           // the helper's exit animation (CSS kf_out)
// The sound and the queue clock start with the helper's first frame, not at launch. The
// backend answers once that frame is drawn (`up`); when it cannot tell, this is the usual
// start-up (python + GTK, measured on a Deck).
const HELPER_STARTUP_MS = 400;
const UP_MS = 30;

/** With more unlocks waiting, cut the on-screen toast down to the user's
 *  "seconds per toast in a queue" (never below what it has already shown, and never
 *  before its sound has finished). */
function shortenForQueue(): void {
  const c = current;
  const secs = getSettings().queueSeconds;
  if (!c || !queue.length || !(secs > 0)) return;
  const end = Math.max(c.shownAt + secs * 1000, Date.now() + 150, c.minEnd);
  if (end < c.endAt) c.endAt = end;
}

async function processQueue(): Promise<void> {
  if (processing) return;
  processing = true;
  try {
    while (queue.length) {
      const item = queue.shift() as QueueItem;
      let shown = false;
      try {
        const card = await renderCard(item.data, item.opts);
        const delay = card ? await pushOverlay(card, item.opts) : null;
        if (delay !== null) {
          shown = true;
          const onShow = item.opts.onShow;
          if (onShow) setTimeout(() => { try { onShow(); } catch { /* ignore */ } }, delay);
          const shownAt = Date.now() + delay;
          const natural = shownAt + Math.max(2000, item.opts.durationMs);
          current = { shownAt, endAt: natural, minEnd: shownAt + (item.opts.soundMs || 0), onShow };
          shortenForQueue();
          let checked = false;
          while (current && Date.now() < current.endAt) {
            await sleep(100);
            // A helper that died right after launch never showed anything.
            if (!checked && Date.now() - current.shownAt > 500) {
              checked = true;
              let alive = true;
              try { alive = !!((await call('overlay_alive')) as any)?.alive; } catch { /* assume ok */ }
              if (!alive) { shown = false; break; }
            }
          }
          if (shown) {
            overlayHealthy = true;
            if (current && current.endAt < natural - 300) {
              // leaving early: ask the helper to play its exit animation now
              try { await call('dismiss_overlay'); } catch { /* ignore */ }
              await sleep(EXIT_MS + 110);
            } else {
              await sleep(120);
            }
          } else {
            overlayHealthy = false;
          }
          current = null;
        } else if (card) {
          overlayHealthy = false;
        }
      } catch (e) {
        console.error('[trophy-toasts] queued toast failed', e);
      }
      current = null;
      if (!shown) { try { item.onFail?.(); } catch { /* ignore */ } }
    }
  } finally {
    processing = false;
  }
}

// --- Stacked mode: several toasts on screen together --------------------------
// One helper stays up and draws every card, one below the other (one above the
// other for bottom positions). Unlocks that arrive together come in a moment apart
// (STACK_STAGGER_MS). Up to MAX_STACK at once, as long as they fit; the rest wait,
// and while they wait for room the cards on screen are cut down to the user's
// "seconds per toast when queued", exactly like the one-at-a-time queue.
const MAX_STACK = 3;
const STACK_GAP = 12;                       // between cards, 1280x800 px (helper: same)
const STACK_SCREEN_H = 800;                 // the 1280x800 frame sizes are given in
const STACK_EDGE = 8;                       // a stack keeps this far from the screen edge
// Unlocks that arrive together come in one after another, this far apart, so each
// card gets its own entrance and its own sound (all at once, the sounds pile up).
const STACK_STAGGER_MS = 1200;
interface StackItem extends QueueItem { card?: Card | null; waitLogged?: boolean; }
interface OnScreen { id: string; h: number; shownAt: number; endAt: number; natural: number; minEnd: number; leaving: number; onShow?: () => void; }
const stackQueue: StackItem[] = [];
const onScreen: OnScreen[] = [];
let stacking = false;
let stackSeq = 0;
let lastStackedAt = 0;
let groupSize = 0;   // cards shown since the screen was last empty

/** Most cards on screen at once (the setting, never above what fits: MAX_STACK). */
function stackLimit(): number {
  const n = Math.floor(Number(getSettings().maxOnScreen ?? MAX_STACK));
  return n > 0 ? Math.min(n, MAX_STACK) : MAX_STACK;
}

function stackUsed(): number {
  return onScreen.reduce((sum, c, i) => sum + c.h + (i ? STACK_GAP : 0), 0);
}

/** Which way the stack grows for these options (mirrors the helper's stack_dir). */
function stackDirOf(opts: ToastOptions): 'down' | 'up' | 'center' {
  if (opts.position === 'custom') return placeOf(opts).dir;
  if (opts.stackDir === 'down' || opts.stackDir === 'up') return opts.stackDir;
  if (opts.position === 'center') return 'center';
  return opts.position.startsWith('bottom') ? 'up' : 'down';
}

/** Height a stack can take, given where its first card sits (position + offset) and
 *  the way it grows. Mirrors the helper's layout in 1280x800 px, so a card is only
 *  sent when it fits and the helper never has to squeeze the stack. */
function stackRoom(opts: ToastOptions, firstH: number): number {
  const pl = placeOf(opts);
  const dir = pl.dir;
  if (dir === 'center') return STACK_SCREEN_H - 2 * 28;
  const base = pl.anchor.startsWith('bottom') ? STACK_SCREEN_H - 28 - firstH
    : pl.anchor === 'center' ? (STACK_SCREEN_H - firstH) / 2 : 28 + 12;
  const y = Math.max(0, Math.min(STACK_SCREEN_H - firstH, base + pl.oy));
  return dir === 'down' ? STACK_SCREEN_H - STACK_EDGE - y : y + firstH - STACK_EDGE;
}

/** Cut the cards on screen down to the user's "seconds per toast in a queue" (never
 *  below what each has already shown, and never before its sound has finished). */
function shortenOnScreen(secs: number): void {
  const now = Date.now();
  for (const c of onScreen) {
    if (c.leaving) continue;
    const end = Math.max(c.shownAt + secs * 1000, now + 150, c.minEnd);
    if (end < c.endAt) c.endAt = end;
  }
}

/** The toast whose `onShow` this is could not play its own sound (Steam's played
 *  instead): it no longer waits for that sound, and goes back to `baseMs` (its
 *  duration before the sound stretched it), or the queue cut. */
export function releaseSoundFloor(onShow: () => void, baseMs: number): void {
  const now = Date.now();
  const back = (c: { shownAt: number; endAt: number; minEnd: number }) => {
    c.minEnd = 0;
    c.endAt = Math.max(now + 150, Math.min(c.endAt, c.shownAt + Math.max(2000, baseMs)));
  };
  if (current && current.onShow === onShow) { back(current); shortenForQueue(); }
  for (const c of onScreen) if (!c.leaving && c.onShow === onShow) back(c);
  shortenStack();
}

/** Cards waiting for room: shorten the ones on screen, oldest first. */
function shortenStack(): void {
  const secs = getSettings().queueSeconds;
  if (!stackQueue.length || !(secs > 0)) return;
  shortenOnScreen(secs);
}

async function runStack(): Promise<void> {
  if (stacking) return;
  stacking = true;
  try {
    while (stackQueue.length || onScreen.length) {
      const now = Date.now();
      // Cards cut short: ask the helper for their exit now.
      for (const c of onScreen) {
        if (!c.leaving && c.endAt < c.natural - 300 && now >= c.endAt) {
          c.leaving = now + EXIT_MS + 60;
          try { await call('dismiss_stack', c.id); } catch { /* ignore */ }
        }
      }
      // Cards whose time is over have left the helper's stack (the others glide in).
      for (let i = onScreen.length - 1; i >= 0; i--) {
        const c = onScreen[i];
        if ((c.leaving && now >= c.leaving) || (!c.leaving && now >= c.natural + 60)) onScreen.splice(i, 1);
      }
      const next = stackQueue[0];
      if (next) {
        // Rendered ahead (also during the stagger pause), so it shows on time. A render
        // already running elsewhere (the Studio's parity check) is waited out, not a failure.
        if (next.card === undefined && rendering) { await sleep(100); continue; }
        if (next.card === undefined) {
          const t0 = Date.now();
          next.card = await renderCard(next.data, next.opts);
          dlog(`stack: rendered in ${Date.now() - t0} ms (${next.card ? 'ok' : 'failed'}), ${onScreen.length} on screen, group ${groupSize}`);
        }
        if (!next.card) {
          stackQueue.shift();
          try { next.onFail?.(); } catch { /* ignore */ }
          continue;
        }
        const size = displaySize(next.card.w, next.card.h, next.opts.overlayScale);
        if (!onScreen.length) groupSize = 0;
        // A full group finishes before the next one starts: the rest wait until the
        // screen is clear, then come in together (a moment apart).
        const room = groupSize < stackLimit() && onScreen.length < MAX_STACK
          && (!onScreen.length || stackUsed() + STACK_GAP + size.h <= stackRoom(next.opts, onScreen[0].h));
        if (!room) {
          if (!next.waitLogged) { next.waitLogged = true; dlog(`stack: waiting (group ${groupSize}/${stackLimit()}, ${onScreen.length} on screen)`); }
          shortenStack();           // waiting for room: the ones on screen go sooner
        } else if (Date.now() - lastStackedAt >= STACK_STAGGER_MS) {
          stackQueue.shift();
          await showStacked(next, next.card, size);
          continue;
        }
      }
      await sleep(100);
    }
  } finally {
    stacking = false;
  }
}

async function showStacked(item: StackItem, card: Card, size: { w: number; h: number }): Promise<void> {
  const opts = item.opts;
  const dur = Math.max(2000, opts.durationMs);
  stackSeq += 1;
  const id = `${Date.now().toString(36)}${stackSeq}`;
  const pl = placeOf(opts);
  let res: any = null;
  try {
    res = await call('stack_overlay', id, card.png, pl.anchor, 28, size.w, size.h, dur,
      animFor(opts.animId), opts.autoDisplayScale !== false, pl.ox, pl.oy,
      pl.dir === 'center' ? 'auto' : pl.dir);
  } catch (e) {
    res = { ok: false, error: String(e) };
  }
  if (!res || res.ok === false) {
    console.error('[trophy-toasts] stack_overlay failed', res && res.error);
    overlayHealthy = false;
    try { item.onFail?.(); } catch { /* ignore */ }
    return;
  }
  // The call returns once the card is up, however long the helper took to get there.
  const delay = res.launched && !res.up ? HELPER_STARTUP_MS : UP_MS;
  lastStackedAt = Date.now() + delay;
  const onShow = opts.onShow;
  if (onShow) setTimeout(() => { try { onShow(); } catch { /* ignore */ } }, delay);
  const shownAt = Date.now() + delay;
  onScreen.push({ id, h: size.h, shownAt, endAt: shownAt + dur, natural: shownAt + dur, minEnd: shownAt + (opts.soundMs || 0), leaving: 0, onShow });
  groupSize++;
  dlog(`stack: shown ${id} for ${dur} ms (group ${groupSize}, ${onScreen.length} on screen)`);
  overlayHealthy = true;
  if (res.launched) {
    // A helper that died right after launch never showed anything.
    setTimeout(() => {
      void (call('overlay_alive') as Promise<any>).then((r) => {
        if (r && r.alive === false && onScreen.some((c) => c.id === id)) {
          overlayHealthy = false;
          onScreen.length = 0;
          try { item.onFail?.(); } catch { /* ignore */ }
        }
      }).catch(() => { /* assume ok */ });
    }, HELPER_STARTUP_MS + 500);
  }
}

/** Enqueue a toast for over-game display. One at a time, in order (default), or
 *  stacked on screen together (the "several at once" setting).
 *  `onFail` runs for an item the overlay couldn't show (e.g. helper unavailable). */
export function enqueueOverlay(data: ToastData, opts: ToastOptions, onFail?: () => void): void {
  // Part of a burst (another toast is up or waiting): it lasts the user's "seconds per
  // toast" too, the last one included, and the ones on screen are cut down to it. A
  // toast never leaves before its own sound has finished, cut or not.
  const secs = getSettings().queueSeconds;
  const burst = !!current || queue.length > 0 || stackQueue.length > 0 || onScreen.length > 0;
  if (burst && secs > 0) {
    const cut = Math.min(opts.durationMs, Math.max(2000, secs * 1000));
    opts = { ...opts, durationMs: Math.max(cut, opts.soundMs || 0) };
    shortenOnScreen(secs);
  }
  if ((getSettings().multiMode === 'stack' || stacking) && !processing) {
    stackQueue.push({ data, opts, onFail });
    dlog(`stack: queued (burst ${burst}, ${stackQueue.length} waiting, ${onScreen.length} on screen)`);
    void runStack();
    return;
  }
  queue.push({ data, opts, onFail });
  shortenForQueue();
  void processQueue();
}

/** Drop everything still waiting (plugin unload). */
export function clearOverlayQueue(): void {
  queue.length = 0;
  stackQueue.length = 0;
  onScreen.length = 0;
  groupSize = 0;
}

/** Stop the current over-game overlay. */
export async function hideOverlay(): Promise<void> {
  try { await call('hide_overlay'); } catch { /* ignore */ }
}

/** Test harness: the exact card PNG (with flag rows) and helper launch size that a
 *  real unlock would send over the game — WITHOUT showing anything. */
export async function renderCardDebug(data: ToastData, opts: ToastOptions): Promise<any> {
  const card = await renderCard(data, opts);
  if (!card) return null;
  const size = displaySize(card.w, card.h, opts.overlayScale);
  return { png: card.png, w: size.w, h: size.h, anim: animFor(opts.animId), dur: Math.max(2000, opts.durationMs) };
}

export async function overlayDebug(data: ToastData, opts: ToastOptions): Promise<any> {
  const out: any = { stage: 'start' };
  try {
    out.stage = 'render';
    const card = await renderCard(data, opts);
    if (!card) { out.ok = false; out.stage = 'render-null'; return out; }
    const size = displaySize(card.w, card.h, opts.overlayScale);
    out.natural = `${card.w}x${card.h}`;
    out.display = `${size.w}x${size.h}`;
    out.pngLen = card.png.length;
    out.stage = 'call';
    out.ok = (await pushOverlay(card, opts)) !== null;
    return out;
  } catch (e: any) {
    out.ok = false;
    out.error = String(e && e.message ? e.message : e);
    out.errStack = String(e && e.stack ? e.stack : '').slice(0, 800);
    return out;
  }
}
