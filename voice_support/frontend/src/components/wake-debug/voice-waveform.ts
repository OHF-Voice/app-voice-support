/**
 * A recording's waveform, with where the satellite's detector fired, where
 * the verifier put the end of the wake word and where Home Assistant was
 * told it ends, and the stretch Kaldi heard the wake phrase in. A click
 * plays from there; a line follows what is playing.
 *
 * Only the waveform is drawn on the canvas. The marks are elements over it,
 * so they take the theme's colors and carry their own labels.
 */
import { consume } from "@lit/context";
import { css, html, LitElement, nothing, type PropertyValues } from "lit";
import { customElement, property, query, state } from "lit/decorators.js";

import type { Recording } from "../../api/types.js";
import { recordingUrl } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import { darkModeContext, localizeContext } from "../../context/index.js";
import { voiceStyles } from "../../styles/shared.js";
import { type MarkKind, waveformMarks } from "../../util/recordings.js";
import { parseWav, peaks } from "../../util/wav.js";
import type { Player } from "./player.js";

const LEGEND: MarkKind[] = ["detection", "kaldi", "placed", "boundary"];

@customElement("voice-waveform")
export class VoiceWaveform extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  /** The waveform is drawn in the theme's color: again when it changes. */
  @consume({ context: darkModeContext, subscribe: true })
  @state()
  private _dark = false;

  @property({ attribute: false }) recording!: Recording;
  @property({ attribute: false }) player!: Player;

  @state() private _samples: Float32Array | null = null;
  @state() private _failed = false;

  @query("canvas") private _canvas?: HTMLCanvasElement;
  @query(".playhead") private _playhead?: HTMLElement;

  private _resize?: ResizeObserver;
  private _stopListening?: () => void;
  private _frame = 0;
  private _loaded: string | null = null;

  static styles = [
    voiceStyles,
    css`
      :host {
        display: block;
      }
      .wave {
        position: relative;
        height: 96px;
        border-radius: var(--wa-border-radius-m);
        background: var(--wa-color-surface-lowered);
        cursor: pointer;
        overflow: hidden;
        /* The waveform is drawn in this color. */
        color: var(--wa-color-text-quiet);
      }
      canvas {
        position: absolute;
        inset: 0;
        width: 100%;
        height: 100%;
      }
      .status {
        position: absolute;
        inset: 0;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: var(--wa-font-size-s);
      }
      .aligned {
        position: absolute;
        top: 0;
        bottom: 0;
        background: color-mix(in srgb, var(--voice-primary), transparent 82%);
        pointer-events: none;
      }
      .mark,
      .playhead {
        position: absolute;
        top: 0;
        bottom: 0;
        width: 2px;
        margin-left: -1px;
        pointer-events: none;
      }
      .playhead {
        background: var(--wa-color-text-normal);
        opacity: 0;
      }
      .playhead.on {
        opacity: 0.8;
      }
      .detection {
        background: var(--voice-warning);
      }
      .kaldi {
        background: var(--voice-primary);
      }
      .placed {
        background: var(--voice-success);
      }
      .boundary {
        background: var(--voice-error);
      }
      .legend {
        display: flex;
        flex-wrap: wrap;
        gap: var(--wa-space-2xs) var(--wa-space-m);
        margin-top: var(--wa-space-xs);
        font-size: var(--wa-font-size-xs);
        color: var(--wa-color-text-quiet);
      }
      .legend span {
        display: inline-flex;
        align-items: center;
        gap: var(--wa-space-2xs);
      }
      .swatch {
        width: 10px;
        height: 10px;
        border-radius: 2px;
      }
      .swatch.aligned {
        position: static;
      }
    `,
  ];

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this._stopListening?.();
    this._stopListening = undefined;
    this._resize?.disconnect();
    this._resize = undefined;
    cancelAnimationFrame(this._frame);
  }

  protected updated(changed: PropertyValues): void {
    if (!this._resize) {
      this._resize = new ResizeObserver(() => this._draw());
      this._resize.observe(this);
    }
    if (changed.has("player") || !this._stopListening) {
      this._stopListening?.();
      this._stopListening = this.player.subscribe(() => this._follow());
      this._follow();
    }
    if (changed.has("recording") && this.recording.id !== this._loaded) {
      void this._load(this.recording.id);
    }
    if (changed.has("_samples") || changed.has("_dark")) this._draw();
  }

  private async _load(id: string): Promise<void> {
    this._loaded = id;
    this._samples = null;
    this._failed = false;
    try {
      const response = await fetch(recordingUrl(id));
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const pcm = parseWav(await response.arrayBuffer());
      if (this._loaded === id) this._samples = pcm.samples;
    } catch (err) {
      console.warn("Cannot load the waveform", id, err);
      if (this._loaded === id) this._failed = true;
    }
  }

  private get _duration(): number {
    return this.recording.audio.duration_ms / 1000;
  }

  private _draw(): void {
    const canvas = this._canvas;
    const samples = this._samples;
    if (!canvas || !samples) return;
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(canvas.clientWidth * ratio));
    const height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (!context) return;
    context.clearRect(0, 0, width, height);
    context.fillStyle = getComputedStyle(canvas).color;

    // Scaled to the loudest sample, so a quiet far-field wake word is still
    // a shape and not a line.
    let loudest = 0.05;
    for (const sample of samples) loudest = Math.max(loudest, Math.abs(sample));
    const columns = peaks(samples, width);
    const middle = height / 2;
    const scale = ((height / 2) * 0.92) / loudest;
    for (let x = 0; x < width; x++) {
      const low = columns[x * 2] * scale;
      const high = columns[x * 2 + 1] * scale;
      context.fillRect(x, middle - high, 1, Math.max(ratio, high - low));
    }
  }

  /** Move the play line while this recording plays. */
  private _follow(): void {
    cancelAnimationFrame(this._frame);
    const playhead = this._playhead;
    if (!playhead || !this.player) return;
    const position = this.player.position(this.recording.id);
    playhead.classList.toggle("on", position !== null && position > 0);
    if (position !== null) {
      playhead.style.left = `${this._percent(position)}%`;
    }
    if (this.player.isPlaying(this.recording.id)) {
      this._frame = requestAnimationFrame(() => this._follow());
    }
  }

  private _percent(seconds: number): number {
    const duration = this._duration;
    if (duration <= 0) return 0;
    return Math.min(100, Math.max(0, (seconds / duration) * 100));
  }

  private _seek(event: MouseEvent): void {
    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const fraction = (event.clientX - box.left) / box.width;
    this.player.play(this.recording, Math.max(0, fraction * this._duration));
  }

  private _inside(seconds: number): boolean {
    return seconds >= 0 && seconds <= this._duration;
  }

  protected render() {
    const { marks, aligned } = waveformMarks(this.recording);
    const shown = marks.filter((mark) => this._inside(mark.at));
    const kinds = new Set(shown.map((mark) => mark.kind));
    return html`
      <div
        class="wave ${this._dark ? "dark" : "light"}"
        role="button"
        aria-label=${this._localize("legend.seek")}
        title=${this._localize("legend.seek")}
        @click=${this._seek}
      >
        <canvas></canvas>
        ${
          aligned && aligned.end > aligned.start
            ? html`<div
                class="aligned"
                style="left: ${this._percent(aligned.start)}%; width: ${
                  this._percent(aligned.end) - this._percent(aligned.start)
                }%"
              ></div>`
            : nothing
        }
        ${shown.map(
          (mark) =>
            html`<div
              class="mark ${mark.kind}"
              style="left: ${this._percent(mark.at)}%"
              title=${this._localize(`legend.${mark.kind}`)}
            ></div>`
        )}
        <div class="playhead"></div>
        ${
          this._samples === null
            ? html`<div class="status">
                ${this._localize(this._failed ? "legend.failed" : "legend.loading")}
              </div>`
            : nothing
        }
      </div>
      <div class="legend">
        ${LEGEND.filter((kind) => kinds.has(kind)).map(
          (kind) =>
            html`<span
              ><span class="swatch ${kind}"></span
              >${this._localize(`legend.${kind}`)}</span
            >`
        )}
        ${
          aligned
            ? html`<span
                ><span class="swatch aligned"></span
                >${this._localize("legend.aligned")}</span
              >`
            : nothing
        }
      </div>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-waveform": VoiceWaveform;
  }
}
