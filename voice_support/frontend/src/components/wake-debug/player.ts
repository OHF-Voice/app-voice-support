/**
 * One recording plays at a time, from one ``<audio>`` element the page
 * owns. Rows and waveforms ask it to play, and listen for what it is doing.
 *
 * It plays each recording at about one loudness (util/loudness.ts), through
 * Web Audio: a gain, then a limiter. An element alone can only be turned
 * down, and most recordings need turning up. Evening out can be switched
 * off, to hear a recording at the level the satellite sent it; the choice is
 * remembered in this browser.
 */
import type { Recording } from "../../api/types.js";
import { recordingUrl } from "../../api/voice-api.js";
import { balanceDb, dbToGain } from "../../util/loudness.js";

const BALANCE_KEY = "voice-support.balance";

/** Seconds a new gain takes to settle: quick, without a click. */
const GAIN_SETTLE = 0.01;

export class Player {
  readonly audio: HTMLAudioElement;
  private _recording: Recording | null = null;
  private _balanced: boolean;
  private _context: AudioContext | null = null;
  private _gain: GainNode | null = null;
  private _noWebAudio = false;
  private readonly _listeners = new Set<() => void>();

  constructor(audio: HTMLAudioElement = new Audio()) {
    this.audio = audio;
    this.audio.preload = "auto";
    for (const event of ["play", "pause", "ended", "emptied", "error"]) {
      this.audio.addEventListener(event, () => this._changed());
    }
    this._balanced = readBalanced();
  }

  /** The recording loaded, playing or not. */
  get current(): string | null {
    return this._recording?.id ?? null;
  }

  isPlaying(id: string): boolean {
    return this.current === id && !this.audio.paused;
  }

  /** Whether recordings play at about one loudness. */
  get balanced(): boolean {
    return this._balanced;
  }

  set balanced(on: boolean) {
    this._balanced = on;
    try {
      localStorage.setItem(BALANCE_KEY, on ? "1" : "0");
    } catch {
      // Storage refused (private browsing): it holds until the page closes.
    }
    this._applyGain();
    this._changed();
  }

  /** How much louder ``recording`` plays than it was sent, in dB. */
  gainDb(recording: Recording): number {
    return this._balanced ? balanceDb(recording.audio.level_db) : 0;
  }

  /** Play ``recording`` from ``from`` seconds, or from where it was. */
  play(recording: Recording, from?: number): void {
    // In the click that asked: browsers start audio only for a gesture.
    this._connect();
    if (this.current !== recording.id) {
      this._recording = recording;
      this.audio.src = recordingUrl(recording.id);
    }
    this._applyGain();
    if (from !== undefined) this.audio.currentTime = from;
    this.audio.play().catch((err: unknown) => {
      // A pause or another play before this one started is not a failure.
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        console.warn("Cannot play", recording.id, err);
      }
    });
    this._changed();
  }

  toggle(recording: Recording): void {
    if (this.isPlaying(recording.id)) this.audio.pause();
    else this.play(recording);
  }

  stop(): void {
    this.audio.pause();
  }

  /** Seconds into ``id``, when it is the one loaded. */
  position(id: string): number | null {
    return this.current === id ? this.audio.currentTime : null;
  }

  /** Call ``listener`` whenever what plays changes; returns the function
   * that stops it. */
  subscribe(listener: () => void): () => void {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  /** The element into a gain and a limiter, once. Without Web Audio the
   * element plays as it is, turned down when a recording is loud. */
  private _connect(): void {
    if (this._context) {
      if (this._context.state === "suspended") void this._context.resume();
      return;
    }
    if (this._noWebAudio || typeof AudioContext === "undefined") {
      this._noWebAudio = true;
      return;
    }
    try {
      const context = new AudioContext();
      const source = context.createMediaElementSource(this.audio);
      const gain = context.createGain();
      // Holds peaks under -3 dBFS. Speech brought to TARGET_DB peaks well
      // under it; what reaches it is a click or a slam made 30 dB louder.
      const limiter = context.createDynamicsCompressor();
      limiter.threshold.value = -3;
      limiter.knee.value = 0;
      limiter.ratio.value = 20;
      limiter.attack.value = 0.001;
      limiter.release.value = 0.1;
      source.connect(gain).connect(limiter).connect(context.destination);
      this._context = context;
      this._gain = gain;
    } catch (err) {
      console.warn("Cannot even out loudness", err);
      this._noWebAudio = true;
    }
  }

  private _applyGain(): void {
    const gain = this._recording ? dbToGain(this.gainDb(this._recording)) : 1;
    if (this._gain && this._context) {
      this._gain.gain.setTargetAtTime(gain, this._context.currentTime, GAIN_SETTLE);
    } else {
      this.audio.volume = Math.min(1, gain);
    }
  }

  private _changed(): void {
    for (const listener of this._listeners) listener();
  }
}

function readBalanced(): boolean {
  try {
    return localStorage.getItem(BALANCE_KEY) !== "0";
  } catch {
    return true;
  }
}
