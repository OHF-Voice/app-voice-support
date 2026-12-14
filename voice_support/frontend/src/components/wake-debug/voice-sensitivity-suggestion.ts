/**
 * On the Debug page: what each sensitivity would have done with the
 * recordings a person tagged, per wake word, and the one to use when another
 * gets clearly more of them right (``wake_debug.suggest_sensitivity``). The
 * server works it out; asked again whenever the tags or the sensitivities
 * change. Only shown once something is tagged.
 */
import { consume } from "@lit/context";
import { css, html, LitElement, nothing, type PropertyValues } from "lit";
import { customElement, state } from "lit/decorators.js";

import "@home-assistant/webawesome/dist/components/button/button.js";

import { apiErrorDetails } from "../../api/api-error.js";
import type {
  Sensitivity,
  SensitivitySuggestion,
  SettingsState,
} from "../../api/types.js";
import type { VoiceApi } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import {
  apiContext,
  localizeContext,
  settingsContext,
  type WakeDebugView,
  wakeDebugContext,
} from "../../context/index.js";
import { voiceStyles } from "../../styles/shared.js";
import { notifyError, notifySuccess } from "../../util/notify.js";
import { suggestionKey } from "../../util/recordings.js";

const ORDER: Sensitivity[] = ["fewer_false_wakes", "balanced", "fewer_misses"];

/** Tagging several in a row asks once. */
const ASK_AFTER_MS = 300;

@customElement("voice-sensitivity-suggestion")
export class VoiceSensitivitySuggestion extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: apiContext })
  private _api?: VoiceApi;

  @consume({ context: wakeDebugContext, subscribe: true })
  @state()
  private _wakeDebug: WakeDebugView | null = null;

  @consume({ context: settingsContext, subscribe: true })
  @state()
  private _settings: SettingsState | null = null;

  @state() private _reports: SensitivitySuggestion[] = [];
  @state() private _saving = false;

  private _asked: string | null = null;
  private _timer: ReturnType<typeof setTimeout> | null = null;

  static styles = [
    voiceStyles,
    css`
      :host {
        display: block;
      }
      .card {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-m);
        padding: var(--wa-space-l);
        background: var(--wa-color-surface-raised);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-l);
      }
      h2 {
        margin: 0;
        font-size: var(--wa-font-size-l);
        font-weight: var(--wa-font-weight-semibold);
      }
      h3 {
        margin: 0;
        font-size: var(--wa-font-size-m);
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
      .wake-word {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-s);
      }
      table {
        border-collapse: collapse;
        font-size: var(--wa-font-size-s);
        width: max-content;
        max-width: 100%;
      }
      th,
      td {
        padding: var(--wa-space-2xs) var(--wa-space-m) var(--wa-space-2xs) 0;
        text-align: start;
      }
      th {
        color: var(--wa-color-text-quiet);
        font-weight: var(--wa-font-weight-normal);
      }
      td.number,
      th.number {
        text-align: end;
        font-variant-numeric: tabular-nums;
      }
      tr.suggested td {
        font-weight: var(--wa-font-weight-semibold);
        color: var(--voice-primary);
      }
      .in-use {
        margin-inline-start: var(--wa-space-2xs);
        color: var(--wa-color-text-quiet);
        font-size: var(--wa-font-size-xs);
        font-weight: var(--wa-font-weight-normal);
      }
      .advice {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--wa-space-s) var(--wa-space-m);
      }
    `,
  ];

  disconnectedCallback(): void {
    super.disconnectedCallback();
    if (this._timer !== null) clearTimeout(this._timer);
    this._timer = null;
    this._asked = null;
  }

  protected updated(changed: PropertyValues): void {
    super.updated(changed);
    const key = suggestionKey(this._wakeDebug?.recordings, this._settings);
    if (key === this._asked || !this._api) return;
    this._asked = key;
    if (this._timer !== null) clearTimeout(this._timer);
    this._timer = setTimeout(() => {
      this._timer = null;
      void this._ask(key);
    }, ASK_AFTER_MS);
  }

  private async _ask(key: string): Promise<void> {
    if (!this._api) return;
    if (!this._wakeDebug?.recordings.some((r) => r.tag !== null)) {
      this._reports = [];
      return;
    }
    try {
      const reports = await this._api.suggestSensitivity();
      // A later change has asked again meanwhile.
      if (key === this._asked) this._reports = reports;
    } catch {
      // A server without settings, or a connection that dropped: asked
      // again with the next change.
      if (key === this._asked) this._asked = null;
    }
  }

  private async _use(report: SensitivitySuggestion): Promise<void> {
    const suggested = report.suggested;
    if (!this._api || !suggested) return;
    this._saving = true;
    try {
      // The app's own sensitivity: follow it again rather than copy it.
      const own = suggested === this._settings?.sensitivity ? null : suggested;
      await this._api.setWakeWordSensitivity(report.wake_word_id, own);
      notifySuccess(
        this._localize("sensitivity.wake_word_saved", {
          wake_word: report.phrase,
          name: this._localize(`sensitivity.${suggested}`),
        })
      );
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
    } finally {
      this._saving = false;
    }
  }

  private _table(report: SensitivitySuggestion) {
    const l = this._localize;
    return html`<table>
      <thead>
        <tr>
          <th>${l("suggest.sensitivity")}</th>
          <th class="number">${l("suggest.right")}</th>
          <th class="number">${l("suggest.false_wakes")}</th>
          <th class="number">${l("suggest.missed")}</th>
        </tr>
      </thead>
      <tbody>
        ${ORDER.filter((step) => report.steps[step]).map((step) => {
          const outcome = report.steps[step];
          return html`<tr class=${step === report.suggested ? "suggested" : ""}>
            <td>
              ${l(`sensitivity.${step}`)}${
                step === report.current
                  ? html`<span class="in-use">(${l("suggest.in_use")})</span>`
                  : nothing
              }
            </td>
            <td class="number">${outcome.right} / ${report.checked}</td>
            <td class="number">${outcome.false_wakes}</td>
            <td class="number">${outcome.missed}</td>
          </tr>`;
        })}
      </tbody>
    </table>`;
  }

  private _advice(report: SensitivitySuggestion) {
    const l = this._localize;
    const name = (step: Sensitivity) => l(`sensitivity.${step}`);
    if (report.suggested) {
      const best = report.steps[report.suggested].right;
      return html`<div class="advice">
        <p>
          ${l("suggest.suggested", {
            name: name(report.suggested),
            right: best,
            total: report.checked,
            more: best - report.steps[report.current].right,
            current: name(report.current),
          })}
        </p>
        <wa-button
          size="small"
          variant="brand"
          ?disabled=${this._saving}
          @click=${() => void this._use(report)}
          >${l("suggest.use", { name: name(report.suggested) })}</wa-button
        >
      </div>`;
    }
    if (Math.min(report.wake_words, report.not_wake_words) < report.min_each) {
      return html`<p class="quiet">
        ${l("suggest.need_more", {
          min: report.min_each,
          wake_words: report.wake_words,
          not_wake_words: report.not_wake_words,
        })}
      </p>`;
    }
    return html`<p class="quiet">
      ${l("suggest.keep", { current: name(report.current) })}
    </p>`;
  }

  protected render() {
    const reports = this._reports.filter((r) => r.tagged > 0);
    if (!reports.length) return nothing;
    const l = this._localize;
    return html`<section class="card">
      <h2>${l("suggest.heading")}</h2>
      <p class="quiet">${l("suggest.intro")}</p>
      ${reports.map(
        (report) =>
          html`<div class="wake-word">
            ${reports.length > 1 ? html`<h3>${report.phrase}</h3>` : nothing}
            ${report.checked > 0 ? this._table(report) : nothing}
            ${report.checked > 0 ? this._advice(report) : nothing}
            ${
              report.skipped > 0
                ? html`<p class="quiet">
                    ${l("suggest.skipped", { count: report.skipped })}
                  </p>`
                : nothing
            }
          </div>`
      )}
    </section>`;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-sensitivity-suggestion": VoiceSensitivitySuggestion;
  }
}
