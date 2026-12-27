/**
 * The Debug page: debug mode for wake word verification. The switch that
 * keeps wake words, what has been kept so far, and the list to listen to
 * and tag them in. Downloads are links the browser follows itself.
 */
import { consume } from "@lit/context";
import { mdiDeleteSweepOutline, mdiDownload } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import { customElement, query, state } from "lit/decorators.js";
import { live } from "lit/directives/live.js";
import { repeat } from "lit/directives/repeat.js";

import "@home-assistant/webawesome/dist/components/button/button.js";
import "@home-assistant/webawesome/dist/components/dropdown/dropdown.js";
import "@home-assistant/webawesome/dist/components/dropdown-item/dropdown-item.js";
import "@home-assistant/webawesome/dist/components/icon/icon.js";
import "@home-assistant/webawesome/dist/components/option/option.js";
import "@home-assistant/webawesome/dist/components/select/select.js";
import "@home-assistant/webawesome/dist/components/switch/switch.js";

import { apiErrorDetails } from "../../api/api-error.js";
import { archiveUrl, type VoiceApi } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import {
  apiContext,
  localizeContext,
  type WakeDebugView,
  wakeDebugContext,
} from "../../context/index.js";
import { emptyStateStyles } from "../../styles/empty-state.js";
import { voiceStyles } from "../../styles/shared.js";
import { formatBytes, satelliteLabel } from "../../util/format.js";
import { notifyError, notifySuccess } from "../../util/notify.js";
import type { Recording } from "../../api/types.js";
import {
  count,
  distinct,
  type Filters,
  group,
  matches,
  NO_FILTERS,
  type OutcomeFilter,
  type TagFilter,
  type WakeWord,
} from "../../util/recordings.js";
import { registerMdiIcons } from "../../util/register-icons.js";
import type { VoiceConfirmDialog } from "../confirm-dialog.js";
import { Player } from "./player.js";

import "../confirm-dialog.js";
import "./voice-recording-row.js";
import "./voice-sensitivity-suggestion.js";

registerMdiIcons({
  "delete-sweep-outline": mdiDeleteSweepOutline,
  download: mdiDownload,
});

/** Rows shown at first, and added by each "Show more". */
const PAGE = 50;

@customElement("voice-wake-debug")
export class VoiceWakeDebug extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: apiContext })
  private _api?: VoiceApi;

  @consume({ context: wakeDebugContext, subscribe: true })
  @state()
  private _wakeDebug: WakeDebugView | null = null;

  @state() private _filters: Filters = NO_FILTERS;
  @state() private _expanded: string | null = null;
  @state() private _shown = PAGE;
  @state() private _playing: string | null = null;
  @state() private _switching = false;
  @state() private _balanced = true;

  @query("voice-confirm-dialog") private _confirm?: VoiceConfirmDialog;

  private readonly _player = new Player();
  private _stopListening?: () => void;
  /** The wake words, worked out again only when the recordings change. */
  private _grouped: { from: readonly Recording[]; wakeWords: WakeWord[] } | null = null;

  static styles = [
    voiceStyles,
    emptyStateStyles,
    css`
      :host {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-l);
      }
      .card {
        background: var(--wa-color-surface-raised);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-l);
      }
      .settings {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-s);
        padding: var(--wa-space-l);
      }
      .settings-head {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: var(--wa-space-s);
      }
      h2 {
        margin: 0;
        font-size: var(--wa-font-size-l);
        font-weight: var(--wa-font-weight-semibold);
      }
      p {
        margin: 0;
        line-height: var(--wa-line-height-normal);
      }
      .quiet {
        color: var(--wa-color-text-quiet);
        font-size: var(--wa-font-size-s);
      }
      .storage {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--wa-space-s);
        margin-top: var(--wa-space-xs);
        padding-top: var(--wa-space-m);
        border-top: var(--wa-border-width-s) solid var(--wa-color-surface-border);
      }
      .storage .stored {
        flex: 1 1 auto;
        color: var(--wa-color-text-quiet);
        font-size: var(--wa-font-size-s);
      }
      .counts {
        display: flex;
        flex-wrap: wrap;
        gap: var(--wa-space-xs);
      }
      .chip {
        display: inline-flex;
        align-items: center;
        gap: var(--wa-space-2xs);
        height: 30px;
        padding: 0 var(--wa-space-s);
        border-radius: var(--wa-border-radius-pill);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        background: var(--wa-color-surface-raised);
        color: var(--wa-color-text-normal);
        font: inherit;
        font-size: var(--wa-font-size-s);
        cursor: pointer;
      }
      .chip:hover {
        box-shadow: var(--voice-hover-ring);
        border-color: transparent;
      }
      .chip:focus-visible {
        outline: var(--voice-focus-outline);
        outline-offset: 2px;
      }
      .chip .dot {
        width: 8px;
        height: 8px;
        border-radius: 50%;
      }
      .dot.accepted {
        background: var(--voice-success);
      }
      .dot.rejected {
        background: var(--voice-error);
      }
      .dot.tagged {
        background: var(--voice-primary);
      }
      .chip.wrong {
        border-color: var(--voice-warning);
        background: color-mix(in srgb, var(--voice-warning), transparent 88%);
      }
      .filters {
        display: flex;
        flex-wrap: wrap;
        gap: var(--wa-space-s);
      }
      .filters wa-select {
        flex: 1 1 10rem;
        max-width: 16rem;
      }
      .filters .balance {
        align-self: flex-end;
        margin-inline-start: auto;
        padding-bottom: var(--wa-space-2xs);
        font-size: var(--wa-font-size-s);
      }
      .list {
        display: flex;
        flex-direction: column;
        overflow: hidden;
      }
      voice-recording-row + voice-recording-row {
        border-top: var(--wa-border-width-s) solid var(--wa-color-surface-border);
      }
      .more {
        align-self: center;
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    this._balanced = this._player.balanced;
    this._stopListening = this._player.subscribe(() => {
      const current = this._player.current;
      this._playing =
        current !== null && this._player.isPlaying(current) ? current : null;
      this._balanced = this._player.balanced;
    });
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this._stopListening?.();
    this._player.stop();
  }

  private async _setEnabled(event: Event): Promise<void> {
    const enabled = (event.target as HTMLInputElement).checked;
    if (!this._api) return;
    this._switching = true;
    try {
      await this._api.setDebugMode(enabled);
      notifySuccess(this._localize(enabled ? "debug.enabled" : "debug.disabled"));
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
      // The switch goes back to what the server says.
      this.requestUpdate();
    } finally {
      this._switching = false;
    }
  }

  private _download(event: CustomEvent<{ item: { value: string } }>): void {
    const link = document.createElement("a");
    link.href = archiveUrl(event.detail.item.value === "tagged");
    link.download = "";
    document.body.append(link);
    link.click();
    link.remove();
  }

  private async _clear(): Promise<void> {
    if (!this._api) return;
    try {
      await this._api.clearRecordings();
      this._player.stop();
      notifySuccess(this._localize("debug.deleted_all"));
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
    }
  }

  private _filter(changes: Partial<Filters>): void {
    this._filters = { ...this._filters, ...changes };
    this._shown = PAGE;
  }

  private _onToggle(event: CustomEvent<string>): void {
    this._expanded = this._expanded === event.detail ? null : event.detail;
  }

  private _settings(view: WakeDebugView, tagged: number) {
    const { state } = view;
    const l = this._localize;
    return html`<section class="card settings">
      <div class="settings-head">
        <h2>${l("debug.heading")}</h2>
        <wa-switch
          .checked=${live(state.enabled)}
          ?disabled=${this._switching}
          @change=${(event: Event) => void this._setEnabled(event)}
          >${l("debug.switch")}</wa-switch
        >
      </div>
      <p>${l("debug.intro")}</p>
      <p class="quiet">${l("debug.where", { limit: state.limit })}</p>
      <div class="storage">
        <span class="stored"
          >${l("debug.stored", { count: state.count, size: formatBytes(state.bytes) })}</span
        >
        <wa-dropdown @wa-select=${this._download}>
          <wa-button
            slot="trigger"
            appearance="outlined"
            size="small"
            with-caret
            ?disabled=${state.count === 0}
          >
            <wa-icon slot="start" library="mdi" name="download"></wa-icon>
            ${l("debug.download")}
          </wa-button>
          <wa-dropdown-item value="all"
            >${l("debug.download_all", { count: state.count })}</wa-dropdown-item
          >
          <wa-dropdown-item value="tagged" ?disabled=${tagged === 0}
            >${l("debug.download_tagged", { count: tagged })}</wa-dropdown-item
          >
        </wa-dropdown>
        <wa-button
          appearance="outlined"
          variant="danger"
          size="small"
          ?disabled=${state.count === 0}
          @click=${() => this._confirm?.open()}
        >
          <wa-icon slot="start" library="mdi" name="delete-sweep-outline"></wa-icon>
          ${l("debug.delete_all")}
        </wa-button>
      </div>
    </section>`;
  }

  private _wakeWords(view: WakeDebugView): WakeWord[] {
    if (this._grouped?.from !== view.recordings) {
      this._grouped = { from: view.recordings, wakeWords: group(view.recordings) };
    }
    return this._grouped.wakeWords;
  }

  private _counts(wakeWords: WakeWord[]) {
    const counts = count(wakeWords);
    const l = this._localize;
    const chip = (
      label: string,
      filters: Partial<Filters>,
      extra: { dot?: string; wrong?: boolean; hint?: string } = {}
    ) =>
      html`<button
        class="chip ${extra.wrong ? "wrong" : ""}"
        title=${extra.hint ?? ""}
        @click=${() => this._filter({ ...NO_FILTERS, ...filters })}
      >
        ${extra.dot ? html`<span class="dot ${extra.dot}"></span>` : nothing}${label}
      </button>`;
    return html`<div class="counts">
      ${chip(l("summary.accepted", { count: counts.accepted }), { outcome: "accepted" }, { dot: "accepted" })}
      ${chip(l("summary.rejected", { count: counts.rejected }), { outcome: "rejected" }, { dot: "rejected" })}
      ${chip(
        l("summary.tagged", { tagged: counts.tagged, total: counts.total }),
        { tag: "untagged" },
        { dot: "tagged" }
      )}
      ${
        counts.falseWakes
          ? chip(
              l("summary.false_wakes", { count: counts.falseWakes }),
              { tag: "wrong", outcome: "accepted" },
              { wrong: true, hint: l("summary.false_wakes_hint") }
            )
          : nothing
      }
      ${
        counts.missed
          ? chip(
              l("summary.missed", { count: counts.missed }),
              { tag: "wrong", outcome: "rejected" },
              { wrong: true, hint: l("summary.missed_hint") }
            )
          : nothing
      }
    </div>`;
  }

  private _filterBar(view: WakeDebugView) {
    const l = this._localize;
    const filters = this._filters;
    const satellites = distinct(view.recordings, "satellite_id");
    const wakeWords = distinct(view.recordings, "wake_word_id");
    const value = (event: Event) => (event.target as HTMLSelectElement).value;
    return html`<div class="filters">
      <wa-select
        size="small"
        label=${l("filters.outcome")}
        .value=${live(filters.outcome)}
        @change=${(event: Event) => this._filter({ outcome: value(event) as OutcomeFilter })}
      >
        <wa-option value="all">${l("filters.all")}</wa-option>
        <wa-option value="accepted">${l("filters.accepted")}</wa-option>
        <wa-option value="rejected">${l("filters.rejected")}</wa-option>
      </wa-select>
      <wa-select
        size="small"
        label=${l("filters.tag")}
        .value=${live(filters.tag)}
        @change=${(event: Event) => this._filter({ tag: value(event) as TagFilter })}
      >
        <wa-option value="all">${l("filters.all")}</wa-option>
        <wa-option value="untagged">${l("filters.untagged")}</wa-option>
        <wa-option value="wake_word">${l("filters.wake_word_tag")}</wa-option>
        <wa-option value="not_wake_word">${l("filters.not_wake_word_tag")}</wa-option>
        <wa-option value="wrong">${l("filters.wrong")}</wa-option>
      </wa-select>
      ${
        satellites.length > 1
          ? html`<wa-select
              size="small"
              label=${l("filters.satellite")}
              .value=${live(filters.satellite ?? "all")}
              @change=${(event: Event) => {
                const chosen = value(event);
                this._filter({ satellite: chosen === "all" ? null : chosen });
              }}
            >
              <wa-option value="all">${l("filters.all")}</wa-option>
              ${satellites.map(
                (id) => html`<wa-option value=${id}>${satelliteLabel(id, l)}</wa-option>`
              )}
            </wa-select>`
          : nothing
      }
      ${
        wakeWords.length > 1
          ? html`<wa-select
              size="small"
              label=${l("filters.wake_word")}
              .value=${live(filters.wakeWord ?? "all")}
              @change=${(event: Event) => {
                const chosen = value(event);
                this._filter({ wakeWord: chosen === "all" ? null : chosen });
              }}
            >
              <wa-option value="all">${l("filters.all")}</wa-option>
              ${wakeWords.map((id) => html`<wa-option value=${id}>${id}</wa-option>`)}
            </wa-select>`
          : nothing
      }
      <wa-switch
        class="balance"
        size="small"
        title=${l("filters.balance_hint")}
        .checked=${live(this._balanced)}
        @change=${(event: Event) =>
          (this._player.balanced = (event.target as HTMLInputElement).checked)}
        >${l("filters.balance")}</wa-switch
      >
    </div>`;
  }

  private _list(view: WakeDebugView, wakeWords: WakeWord[]) {
    const l = this._localize;
    if (view.recordings.length === 0) {
      return html`<p class="empty-message empty-message--dashed">
        ${l(view.state.enabled ? "debug.empty_on" : "debug.empty_off")}
      </p>`;
    }
    const matching = wakeWords.filter((w) => matches(w, this._filters));
    if (matching.length === 0) {
      return html`<p class="empty-message empty-message--dashed">
        ${l("debug.nothing_matches")}
      </p>`;
    }
    const shown = matching.slice(0, this._shown);
    const more = Math.min(PAGE, matching.length - shown.length);
    return html`<div class="card list" role="list">
        ${repeat(
          shown,
          (wakeWord) => wakeWord.id,
          (wakeWord) =>
            html`<voice-recording-row
              role="listitem"
              .recording=${wakeWord.lead}
              .wakeWord=${wakeWord}
              .player=${this._player}
              .playingId=${this._playing}
              .expanded=${this._expanded === wakeWord.id}
              @toggle-recording=${this._onToggle}
            ></voice-recording-row>`
        )}
      </div>
      ${
        more > 0
          ? html`<wa-button
              class="more"
              appearance="plain"
              @click=${() => (this._shown += PAGE)}
              >${l("debug.show_more", { count: more })}</wa-button
            >`
          : nothing
      }`;
  }

  protected render() {
    const view = this._wakeDebug;
    if (!view) return nothing;
    const tagged = view.recordings.filter((r) => r.tag !== null).length;
    const wakeWords = this._wakeWords(view);
    return html`
      ${this._settings(view, tagged)}
      <voice-sensitivity-suggestion></voice-sensitivity-suggestion>
      ${
        view.recordings.length > 0
          ? html`${this._counts(wakeWords)} ${this._filterBar(view)}`
          : nothing
      }
      ${this._list(view, wakeWords)}
      <voice-confirm-dialog
        destructive
        .heading=${this._localize("debug.delete_all_heading")}
        .message=${this._localize("debug.delete_all_message", {
          count: view.state.count,
        })}
        .confirmLabel=${this._localize("debug.delete_all")}
        @confirm=${() => void this._clear()}
      ></voice-confirm-dialog>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-wake-debug": VoiceWakeDebug;
  }
}
