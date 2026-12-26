/**
 * Everything kept about one wake word: its waveform, what Voice Support made
 * of it and how, and the raw record as the archive has it.
 */
import { consume } from "@lit/context";
import { mdiDeleteOutline, mdiDownload } from "@mdi/js";
import {
  css,
  html,
  LitElement,
  nothing,
  type PropertyValues,
  type TemplateResult,
} from "lit";
import { customElement, property, state } from "lit/decorators.js";

import "@home-assistant/webawesome/dist/components/button/button.js";
import "@home-assistant/webawesome/dist/components/icon/icon.js";

import { apiErrorDetails } from "../../api/api-error.js";
import type { Recording } from "../../api/types.js";
import { recordingUrl, type VoiceApi } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import { apiContext, localizeContext } from "../../context/index.js";
import { voiceStyles } from "../../styles/shared.js";
import {
  formatFull,
  heardState,
  isSensitivity,
  reasonText,
  satelliteLabel,
  score,
} from "../../util/format.js";
import { notifyError, notifySuccess } from "../../util/notify.js";
import { registerMdiIcons } from "../../util/register-icons.js";
import type { Player } from "./player.js";

import "./voice-waveform.js";

registerMdiIcons({ "delete-outline": mdiDeleteOutline, download: mdiDownload });

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

@customElement("voice-recording-detail")
export class VoiceRecordingDetail extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: apiContext })
  private _api?: VoiceApi;

  @property({ attribute: false }) recording!: Recording;
  @property({ attribute: false }) player!: Player;

  @state() private _deleting = false;

  private _stopListening?: () => void;

  static styles = [
    voiceStyles,
    css`
      :host {
        display: block;
      }
      voice-waveform {
        padding-top: var(--wa-space-s);
      }
      dl {
        display: grid;
        grid-template-columns: minmax(8rem, max-content) 1fr;
        gap: var(--wa-space-2xs) var(--wa-space-m);
        margin: var(--wa-space-m) 0 0;
        font-size: var(--wa-font-size-s);
      }
      dt {
        color: var(--wa-color-text-quiet);
      }
      dd {
        margin: 0;
        overflow-wrap: anywhere;
      }
      code {
        font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
        font-size: 0.92em;
        color: var(--wa-color-text-quiet);
      }
      ul {
        margin: 0;
        padding: 0;
        list-style: none;
      }
      details {
        margin-top: var(--wa-space-m);
        font-size: var(--wa-font-size-s);
      }
      summary {
        cursor: pointer;
        color: var(--wa-color-text-quiet);
      }
      pre {
        margin: var(--wa-space-xs) 0 0;
        padding: var(--wa-space-s);
        max-height: 20rem;
        overflow: auto;
        border-radius: var(--wa-border-radius-m);
        background: var(--wa-color-surface-lowered);
        font-size: var(--wa-font-size-xs);
      }
      .actions {
        display: flex;
        flex-wrap: wrap;
        justify-content: flex-end;
        gap: var(--wa-space-s);
        margin-top: var(--wa-space-m);
      }
      @media (max-width: 600px) {
        dl {
          grid-template-columns: 1fr;
        }
        dd {
          margin-bottom: var(--wa-space-xs);
        }
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    // Says how much louder it plays, which evening out changes.
    this._stopListening = this.player?.subscribe(() => this.requestUpdate());
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this._stopListening?.();
    this._stopListening = undefined;
  }

  protected willUpdate(changed: PropertyValues): void {
    if (changed.has("player") && this.isConnected) {
      this._stopListening?.();
      this._stopListening = this.player.subscribe(() => this.requestUpdate());
    }
  }

  private async _delete(): Promise<void> {
    if (!this._api || this._deleting) return;
    this._deleting = true;
    try {
      await this._api.deleteRecordings([this.recording.id]);
      if (this.player.current === this.recording.id) this.player.stop();
      notifySuccess(this._localize("detail.deleted"));
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
    } finally {
      this._deleting = false;
    }
  }

  private _ms(value: number | null): string {
    return value === null
      ? this._localize("detail.none")
      : this._localize("detail.ms", { ms: value });
  }

  private _facts(): [string, TemplateResult | string][] {
    const r = this.recording;
    const l = this._localize;
    const detail = r.verdict?.detail ?? {};
    const facts: [string, TemplateResult | string][] = [];

    facts.push([l("detail.heard"), formatFull(r.time)]);
    facts.push([
      l("detail.satellite"),
      html`${satelliteLabel(r.satellite_id, l)} <code>${r.satellite_id ?? ""}</code>`,
    ]);
    const device = r.satellite_device;
    if (device) {
      const made = [device.manufacturer, device.model].filter(Boolean).join(" ");
      const parts = [
        made,
        device.sw_version ? l("detail.firmware", { version: device.sw_version }) : "",
        device.hw_version ? l("detail.hardware", { version: device.hw_version }) : "",
      ].filter(Boolean);
      if (parts.length) facts.push([l("detail.device"), parts.join(" · ")]);
    }
    facts.push([
      l("detail.wake_word"),
      html`${r.wake_word} <code>${r.wake_word_id}</code>`,
    ]);
    const reason = reasonText(r, l);
    facts.push([
      l("detail.answer"),
      html`${l(`outcome.${r.outcome}`)}${reason ? ` · ${reason}` : ""}
      ${r.reason ? html`<code>${r.reason}</code>` : nothing}`,
    ]);
    facts.push([l("detail.answered_in"), this._ms(r.answer_ms)]);
    facts.push([
      l("detail.detection"),
      l("detail.detection_value", { ms: r.detection_ms }),
    ]);
    if (r.boundary_ms !== null) {
      facts.push([
        l("detail.boundary"),
        l("detail.boundary_value", { ms: r.boundary_ms }),
      ]);
    }

    if (num(detail.lr_prefix) !== null || num(detail.lr_last) !== null) {
      const decode = num(detail.decode_ms);
      const rival =
        typeof detail.confusable_words === "string" && detail.confusable_words
          ? detail.confusable_words
          : null;
      facts.push([
        l("detail.kaldi"),
        html`${l("detail.kaldi_value", {
          prefix: score(detail.lr_prefix),
          last: score(detail.lr_last),
          margin: score(detail.confusable_margin),
        })}${rival ? html` · ${l("detail.kaldi_rival")} “${rival}”` : nothing}${
          decode !== null
            ? html` · ${l("detail.decode", { ms: Math.round(decode) })}`
            : nothing
        }`,
      ]);
    }
    // On a rejection, whether it overturned it; on an acceptance (a wake
    // word it can veto), whether it rejected it after all.
    const opinion = detail.second_opinion as
      { overturned?: boolean; vetoed?: boolean; score?: number } | undefined;
    if (opinion && typeof opinion === "object") {
      const verdict =
        typeof opinion.vetoed === "boolean"
          ? opinion.vetoed
            ? "detail.vetoed"
            : "detail.agreed"
          : opinion.overturned
            ? "detail.overturned"
            : "detail.upheld";
      facts.push([
        l("detail.second_opinion"),
        l("detail.second_opinion_value", {
          verdict: l(verdict),
          score: score(opinion.score),
        }),
      ]);
    }
    const placed = num(detail.placed_ms);
    if (placed !== null) {
      facts.push([
        l("detail.placed"),
        l("detail.placed_value", {
          ms: placed,
          spelled: typeof detail.placed_as === "string" ? detail.placed_as : "",
        }),
      ]);
    }
    const level = r.audio.level_db ?? null;
    if (level !== null) {
      const gain = Math.round(this.player.gainDb(r));
      facts.push([
        l("detail.loudness"),
        html`${l("detail.loudness_value", {
          level,
          background: r.audio.background_db ?? "—",
        })}${
          gain !== 0
            ? html` ·
              ${l(gain > 0 ? "detail.played_louder" : "detail.played_quieter", {
                db: Math.abs(gain),
              })}`
            : nothing
        }`,
      ]);
    }
    if (r.clarity_db !== null) {
      facts.push([l("detail.clarity"), l("detail.clarity_value", { db: r.clarity_db })]);
    }
    if (r.satellites && r.satellites.length > 1) {
      facts.push([
        l("detail.satellites"),
        html`<ul>
          ${r.satellites.map(
            (heard) =>
              html`<li>
                ${satelliteLabel(heard.satellite, l)}
                ${heard.clarity_db !== null ? html` · ${heard.clarity_db} dB` : nothing}
                ${heard.after_ms ? html` · +${heard.after_ms} ms` : nothing} ·
                ${heard.answered ? l("detail.answered_here") : heardState(heard.state, l)}
              </li>`
          )}
        </ul>`,
      ]);
    }
    const verifier = r.verifier;
    if (typeof verifier.name === "string") {
      const split = typeof verifier.split === "string" ? verifier.split : "";
      facts.push([
        l("detail.verifier"),
        html`${split ? l("detail.verifier_value", { name: verifier.name, split }) : verifier.name}${
          typeof verifier.second_opinion === "boolean"
            ? html` ·
              ${l(
                verifier.second_opinion
                  ? "detail.second_opinion_ready"
                  : "detail.second_opinion_loading"
              )}`
            : nothing
        }${
          isSensitivity(verifier.sensitivity)
            ? html` ·
              ${l("detail.verifier_sensitivity", {
                sensitivity: l(`sensitivity.${verifier.sensitivity}`),
              })}`
            : nothing
        }`,
      ]);
    }
    const versions = [
      r.app_version ? l("detail.app_version", { version: r.app_version }) : "",
      r.home_assistant_version
        ? l("detail.home_assistant_version", { version: r.home_assistant_version })
        : "",
      r.server?.machine ? l("detail.machine", { machine: r.server.machine }) : "",
    ].filter(Boolean);
    if (versions.length) facts.push([l("detail.versions"), versions.join(" · ")]);
    if (r.tagged_at) facts.push([l("detail.tagged"), formatFull(r.tagged_at)]);
    return facts;
  }

  protected render() {
    const recording = this.recording;
    return html`
      <voice-waveform .recording=${recording} .player=${this.player}></voice-waveform>
      <dl>
        ${this._facts().map(
          ([term, value]) =>
            html`<dt>${term}</dt>
              <dd>${value}</dd>`
        )}
      </dl>
      <details>
        <summary>${this._localize("detail.everything")}</summary>
        <pre>${JSON.stringify(recording, null, 2)}</pre>
      </details>
      <div class="actions">
        <wa-button
          appearance="outlined"
          size="small"
          href=${recordingUrl(recording.id)}
          download="${recording.id}.wav"
        >
          <wa-icon slot="start" library="mdi" name="download"></wa-icon>
          ${this._localize("detail.download_audio")}
        </wa-button>
        <wa-button
          appearance="outlined"
          variant="danger"
          size="small"
          ?loading=${this._deleting}
          @click=${() => void this._delete()}
        >
          <wa-icon slot="start" library="mdi" name="delete-outline"></wa-icon>
          ${this._localize("detail.delete")}
        </wa-button>
      </div>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-recording-detail": VoiceRecordingDetail;
  }
}
