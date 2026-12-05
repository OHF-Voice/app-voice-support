/**
 * One kept wake word: play it, see what Voice Support answered, tag whether
 * the wake word was really there, and open its details. Expanding and
 * collapsing is the list's to decide: the row asks with ``toggle-recording``.
 *
 * A wake word several satellites heard is one row, showing the recording
 * that decided it (``WakeWord.lead``). Its tag is every recording's; opened,
 * it lists the other satellites' recordings as rows of their own, nested,
 * which can each be played, opened and tagged apart.
 */
import { consume } from "@lit/context";
import { mdiCheck, mdiChevronDown, mdiClose, mdiPause, mdiPlay } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import { customElement, property, state } from "lit/decorators.js";

import "@home-assistant/webawesome/dist/components/badge/badge.js";
import "@home-assistant/webawesome/dist/components/icon/icon.js";

import { apiErrorDetails } from "../../api/api-error.js";
import type { Recording, Tag } from "../../api/types.js";
import type { VoiceApi } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import { apiContext, localizeContext } from "../../context/index.js";
import { voiceStyles } from "../../styles/shared.js";
import { fireEvent } from "../../util/fire-event.js";
import { formatHeard, reasonText, satelliteLabel } from "../../util/format.js";
import { notifyError } from "../../util/notify.js";
import { answerOf, judge, members, type WakeWord } from "../../util/recordings.js";
import { registerMdiIcons } from "../../util/register-icons.js";
import type { Player } from "./player.js";

import "./voice-recording-detail.js";

registerMdiIcons({
  check: mdiCheck,
  "chevron-down": mdiChevronDown,
  close: mdiClose,
  pause: mdiPause,
  play: mdiPlay,
});

const ANSWER_VARIANT = {
  accepted: "success",
  elsewhere: "brand",
  rejected: "danger",
  unanswered: "neutral",
} as const;

@customElement("voice-recording-row")
export class VoiceRecordingRow extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: apiContext })
  private _api?: VoiceApi;

  /** The recording shown: the wake word's lead, when there is one. */
  @property({ attribute: false }) recording!: Recording;
  /** Every satellite's recording of it; null for a nested row. */
  @property({ attribute: false }) wakeWord: WakeWord | null = null;
  @property({ attribute: false }) player!: Player;
  /** The recording playing, wherever it is. */
  @property({ attribute: false }) playingId: string | null = null;
  @property({ type: Boolean, reflect: true }) expanded = false;
  @property({ type: Boolean, reflect: true }) nested = false;

  @state() private _tagging = false;
  /** The other satellite's recording opened inside this one. */
  @state() private _open: string | null = null;

  static styles = [
    voiceStyles,
    css`
      :host {
        display: block;
      }
      .summary {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--wa-space-xs) var(--wa-space-m);
        padding: var(--wa-space-s) var(--wa-space-m);
        cursor: pointer;
      }
      .summary:hover {
        background: var(--voice-tint-faint);
      }
      :host([expanded]) .summary {
        background: var(--voice-tint-faint);
      }
      .round {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        flex: none;
        width: 36px;
        height: 36px;
        border-radius: 50%;
        border: none;
        background: var(--voice-primary-light);
        color: var(--voice-primary);
        cursor: pointer;
        font-size: 1.25rem;
      }
      .round:hover {
        background: var(--voice-tint-strong);
      }
      .round:focus-visible,
      .tag:focus-visible,
      .expand:focus-visible {
        outline: var(--voice-focus-outline);
        outline-offset: 2px;
      }
      .when,
      .what {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-3xs);
        min-width: 0;
      }
      .when {
        flex: 0 0 8.5rem;
      }
      .what {
        flex: 1 1 12rem;
      }
      .time,
      .wake-word {
        font-weight: var(--wa-font-weight-semibold);
      }
      .satellite,
      .reason {
        font-size: var(--wa-font-size-s);
        color: var(--wa-color-text-quiet);
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .answer {
        display: flex;
        align-items: center;
        gap: var(--wa-space-xs);
        min-width: 0;
      }
      .end {
        display: flex;
        align-items: center;
        gap: var(--wa-space-s);
        margin-inline-start: auto;
      }
      .tags {
        display: inline-flex;
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-m);
        overflow: hidden;
        background: var(--wa-color-surface-raised);
      }
      .tag {
        display: inline-flex;
        align-items: center;
        gap: var(--wa-space-2xs);
        height: 34px;
        padding: 0 var(--wa-space-s);
        border: none;
        background: transparent;
        color: var(--wa-color-text-normal);
        font: inherit;
        font-size: var(--wa-font-size-s);
        white-space: nowrap;
        cursor: pointer;
      }
      .tag + .tag {
        border-inline-start: var(--wa-border-width-s) solid var(--wa-color-surface-border);
      }
      .tag:hover:not(:disabled) {
        background: var(--voice-tint);
      }
      .tag:disabled {
        cursor: progress;
      }
      .tag.yes[aria-pressed="true"] {
        background: var(--voice-success);
        color: white;
      }
      .tag.no[aria-pressed="true"] {
        background: var(--voice-error);
        color: white;
      }
      .expand {
        display: inline-flex;
        border: none;
        background: transparent;
        color: var(--wa-color-text-quiet);
        font-size: 1.25rem;
        padding: var(--wa-space-2xs);
        border-radius: var(--wa-border-radius-m);
        cursor: pointer;
        transition: transform 0.15s;
      }
      :host([expanded]) .expand {
        transform: rotate(180deg);
      }
      .opened {
        padding: 0 var(--wa-space-m) var(--wa-space-m);
        background: var(--voice-tint-faint);
      }
      .more {
        margin-inline-start: var(--wa-space-2xs);
        padding: 0 var(--wa-space-2xs);
        border-radius: var(--wa-border-radius-s);
        background: var(--voice-tint);
        color: var(--wa-color-text-normal);
        font-size: var(--wa-font-size-xs);
      }
      .mixed {
        font-size: var(--wa-font-size-xs);
        color: var(--wa-color-text-quiet);
      }
      .others {
        margin-top: var(--wa-space-m);
      }
      .others h3 {
        margin: 0 0 var(--wa-space-xs);
        font-size: var(--wa-font-size-s);
        font-weight: var(--wa-font-weight-semibold);
        color: var(--wa-color-text-quiet);
      }
      .others-list {
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-m);
        overflow: hidden;
        background: var(--wa-color-surface-default);
      }
      .others-list voice-recording-row + voice-recording-row {
        border-top: var(--wa-border-width-s) solid var(--wa-color-surface-border);
      }
      :host([nested]) .summary {
        padding: var(--wa-space-xs) var(--wa-space-s);
      }
      :host([nested]) .opened {
        padding: 0 var(--wa-space-s) var(--wa-space-s);
      }
      @media (max-width: 600px) {
        .when {
          flex-basis: auto;
        }
        .end {
          width: 100%;
          flex-wrap: wrap;
          justify-content: flex-end;
        }
      }
    `,
  ];

  private _toggleExpanded(): void {
    fireEvent(this, "toggle-recording", this.wakeWord?.id ?? this.recording.id);
  }

  /** A nested row asking to open or close: this row decides, not the list. */
  private _toggleOther(event: CustomEvent<string>): void {
    event.stopPropagation();
    this._open = this._open === event.detail ? null : event.detail;
  }

  private _play(event: Event): void {
    event.stopPropagation();
    this.player.toggle(this.recording);
  }

  private async _tag(event: Event, tag: Tag): Promise<void> {
    event.stopPropagation();
    if (!this._api || this._tagging) return;
    // Pressing the tag it has takes it off again; when its satellites'
    // recordings are tagged differently, it tags them all alike instead.
    const wakeWord = this.wakeWord;
    const next = this.recording.tag === tag && !wakeWord?.mixed ? null : tag;
    const ids = wakeWord ? members(wakeWord).map((r) => r.id) : [this.recording.id];
    this._tagging = true;
    try {
      await this._api.tagRecordings(ids, next);
    } catch (err) {
      notifyError(this._localize("tag.failed", { details: apiErrorDetails(err) }));
    } finally {
      this._tagging = false;
    }
  }

  private _tagButton(tag: Tag, icon: string, className: string) {
    return html`<button
      class="tag ${className}"
      aria-pressed=${this.recording.tag === tag ? "true" : "false"}
      title=${this._localize(
        this.wakeWord?.others.length ? `tag.${tag}_all_hint` : `tag.${tag}_hint`
      )}
      ?disabled=${this._tagging}
      @click=${(event: Event) => void this._tag(event, tag)}
    >
      <wa-icon library="mdi" name=${icon}></wa-icon>${this._localize(`tag.${tag}`)}
    </button>`;
  }

  private _others(wakeWord: WakeWord) {
    const l = this._localize;
    return html`<section class="others">
      <h3>${l("recording.also_heard", { count: wakeWord.others.length })}</h3>
      <div class="others-list" @toggle-recording=${this._toggleOther}>
        ${wakeWord.others.map(
          (other) =>
            html`<voice-recording-row
              nested
              .recording=${other}
              .player=${this.player}
              .playingId=${this.playingId}
              .expanded=${this._open === other.id}
            ></voice-recording-row>`
        )}
      </div>
    </section>`;
  }

  protected render() {
    const recording = this.recording;
    const wakeWord = this.wakeWord;
    const l = this._localize;
    const playing = this.playingId === recording.id;
    const answer = answerOf(recording);
    const reason = reasonText(recording, l);
    const judgment = judge(recording);
    const wrong = judgment === "false_wake" || judgment === "missed";
    const others = wakeWord?.others ?? [];
    return html`
      <div class="summary" @click=${this._toggleExpanded}>
        <button
          class="round"
          aria-label=${l(playing ? "recording.pause" : "recording.play")}
          @click=${this._play}
        >
          <wa-icon library="mdi" name=${playing ? "pause" : "play"}></wa-icon>
        </button>
        <div class="when">
          <span class="time">${formatHeard(recording.time)}</span>
          <span class="satellite" title=${recording.satellite_id ?? ""}
            >${satelliteLabel(recording.satellite_id, l)}${
              others.length
                ? html`<span
                    class="more"
                    title=${l("recording.also_heard_by", {
                      satellites: others
                        .map((r) => satelliteLabel(r.satellite_id, l))
                        .join(", "),
                    })}
                    >+${others.length}</span
                  >`
                : nothing
            }</span
          >
        </div>
        <div class="what">
          <span class="wake-word">${recording.wake_word}</span>
          <span class="answer">
            <wa-badge variant=${ANSWER_VARIANT[answer]} appearance="filled-outlined"
              >${l(`outcome.${answer}`)}</wa-badge
            >
            ${reason ? html`<span class="reason" title=${reason}>${reason}</span>` : nothing}
          </span>
        </div>
        <div class="end">
          ${
            wrong
              ? html`<wa-badge
                  variant="warning"
                  pill
                  title=${this._localize(`judgment.${judgment}_hint`)}
                  >${this._localize(`judgment.${judgment}`)}</wa-badge
                >`
              : nothing
          }
          ${
            wakeWord?.mixed
              ? html`<span class="mixed" title=${l("tag.mixed_hint")}
                  >${l("tag.mixed")}</span
                >`
              : nothing
          }
          <div
            class="tags"
            role="group"
            aria-label=${this._localize("filters.tag")}
            @click=${(event: Event) => event.stopPropagation()}
          >
            ${this._tagButton("wake_word", "check", "yes")}
            ${this._tagButton("not_wake_word", "close", "no")}
          </div>
          <button
            class="expand"
            aria-expanded=${this.expanded ? "true" : "false"}
            aria-label=${this._localize("recording.details")}
            @click=${(event: Event) => {
              event.stopPropagation();
              this._toggleExpanded();
            }}
          >
            <wa-icon library="mdi" name="chevron-down"></wa-icon>
          </button>
        </div>
      </div>
      ${
        this.expanded
          ? html`<div class="opened">
              <voice-recording-detail
                .recording=${recording}
                .player=${this.player}
              ></voice-recording-detail>
              ${wakeWord && others.length ? this._others(wakeWord) : nothing}
            </div>`
          : nothing
      }
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-recording-row": VoiceRecordingRow;
  }
}
