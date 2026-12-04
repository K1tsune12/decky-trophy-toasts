// Loads the plugin's achievement sounds (bundled or user-picked) as data: URIs
// via the Python backend — CEF can't load raw filesystem paths in <audio> — and
// plays them. We play our OWN sound directly here; the native achievement sound
// is suppressed separately (see achievements.ts).

import { call } from '@decky/api';

import { AchSettings, SoundSlot, effectiveVolume, getSettings } from './settings';

interface SoundDataRes {
  ok: boolean;
  uri?: string;
  error?: string;
}

export class SoundPlayer {
  // One element per sound that is playing: a new sound never cuts the tail of the
  // previous one (several unlocks close together each get theirs).
  private playing = new Set<HTMLAudioElement>();
  private cache = new Map<string, string>(); // source -> data: URI
  private lengths = new Map<string, number>(); // source -> length in ms

  /** Warm the cache for both configured slots so playback is instant. */
  preloadEnabled(): void {
    const s = getSettings();
    for (const slot of [s.soundCommon, s.soundRare]) {
      if (slot.enabled && slot.path) void this.preload(slot.path);
    }
  }

  async preload(source: string): Promise<string | undefined> {
    if (!source) return undefined;
    const cached = this.cache.get(source);
    if (cached) return cached;
    try {
      const res = await call<[string], SoundDataRes>('read_sound_data_uri', source);
      if (res?.ok && res.uri) {
        this.cache.set(source, res.uri);
        await this.measure(source, res.uri);
        return res.uri;
      }
      console.warn(`[achievement-toasts] could not load sound "${source}": ${res?.error}`);
    } catch (e) {
      console.error('[achievement-toasts] backend read_sound_data_uri failed', e);
    }
    return undefined;
  }

  /** How long a slot's sound plays, in ms (0 = off, silent, or not loaded yet). A
   *  toast never leaves before its sound has finished (see overlay.ts). */
  lengthMs(slot?: SoundSlot): number {
    if (!slot || !slot.enabled || !slot.path || !(effectiveVolume(slot.volume) > 0)) return 0;
    return this.lengths.get(slot.path) || 0;
  }

  /** Load a slot's sound (if needed) and return its length in ms. */
  async loadLength(slot?: SoundSlot): Promise<number> {
    if (!slot || !slot.enabled || !slot.path) return 0;
    if (!this.lengths.has(slot.path)) await this.preload(slot.path);
    return this.lengthMs(slot);
  }

  /** Read a sound's length from its metadata (no playback). */
  private measure(source: string, uri: string): Promise<void> {
    return new Promise<void>((resolve) => {
      let done = false;
      const finish = (ms?: number) => {
        if (done) return;
        done = true;
        if (ms && isFinite(ms) && ms > 0) this.lengths.set(source, Math.round(ms));
        resolve();
      };
      try {
        const a = new Audio();
        a.preload = 'metadata';
        a.addEventListener('loadedmetadata', () => finish(a.duration * 1000));
        a.addEventListener('error', () => finish());
        setTimeout(() => finish(), 2000);
        a.src = uri;
      } catch {
        finish();
      }
    });
  }

  /** Play the sound for a tier. Does nothing if that slot is disabled/empty. */
  async play(rare: boolean): Promise<void> {
    const s: AchSettings = getSettings();
    const slot: SoundSlot = rare ? s.soundRare : s.soundCommon;
    if (!slot.enabled || !slot.path) return;
    const uri = this.cache.get(slot.path) ?? (await this.preload(slot.path));
    if (uri) this.playUri(uri, effectiveVolume(slot.volume));
  }

  /** Play a given slot value (the resolved per-game / preset sound). Resolves
   *  true once it is playing; false when the slot is off/empty, the file could not
   *  be loaded or the audio refused to play. */
  async playValue(slot?: SoundSlot): Promise<boolean> {
    if (!slot || !slot.enabled || !slot.path) return false;
    const uri = this.cache.get(slot.path) ?? (await this.preload(slot.path));
    if (!uri) return false;
    return this.playUri(uri, effectiveVolume(slot.volume));
  }

  /** Play a specific slot regardless of the rare flag (used by the Test buttons). */
  async playSlot(which: 'soundCommon' | 'soundRare'): Promise<void> {
    const slot = getSettings()[which];
    if (!slot.path) return;
    const uri = this.cache.get(slot.path) ?? (await this.preload(slot.path));
    if (uri) this.playUri(uri, effectiveVolume(slot.volume));
  }

  private playUri(uri: string, volume: number): Promise<boolean> {
    try {
      const audio = new Audio(uri);
      audio.volume = Math.max(0, Math.min(1, volume));
      const done = () => { this.playing.delete(audio); };
      audio.addEventListener('ended', done);
      audio.addEventListener('error', done);
      this.playing.add(audio);
      return audio.play().then(() => true, () => { done(); return false; });
    } catch (e) {
      console.error('[achievement-toasts] failed to play sound', e);
      return Promise.resolve(false);
    }
  }

  deinit(): void {
    this.playing.forEach((a) => { try { a.pause(); } catch { /* ignore */ } });
    this.playing.clear();
    this.cache.clear();
    this.lengths.clear();
  }
}
