/**
 * The wake word sensitivity, on the Settings page: three steps from fewer
 * false wakes to fewer misses, applied by the server as soon as one is
 * picked (``settings.py``). A wake word's own is set with the rest of it,
 * in ``voice-wake-words.ts``. Only shown when there are wake words to verify.
 */
import { consume } from "@lit/context";
import { css, html, LitElement, nothing } from "lit";
import { customElement, state } from "lit/decorators.js";
import { live } from "lit/directives/live.js";

import "@home-assistant/webawesome/dist/components/radio/radio.js";
import "@home-assistant/webawesome/dist/components/radio-group/radio-group.js";

import { apiErrorDetails } from "../../api/api-error.js";
import type { Sensitivity, SettingsState } from "../../api/types.js";
import type { VoiceApi } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import { apiContext, localizeContext, settingsContext } from "../../context/index.js";
import { voiceStyles } from "../../styles/shared.js";
import { isSensitivity } from "../../util/format.js";
import { notifyError, notifySuccess } from "../../util/notify.js";

@customElement("voice-sensitivity")
export class VoiceSensitivity extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: apiContext })
  private _api?: VoiceApi;

  @consume({ context: settingsContext, subscribe: true })
  @state()
  private _settings: SettingsState | null = null;

  @state() private _saving = false;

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
      p {
        margin: 0;
        line-height: var(--wa-line-height-normal);
      }
      /* The HA build of wa-radio wraps its checked state in :where(), which
         loses to its own unchecked style: the dot never shows. */
      wa-radio:state(checked)::part(control) {
        color: var(--wa-form-control-activated-color);
        border-color: var(--wa-form-control-activated-color);
      }
      wa-radio[state-checked]::part(control) {
        color: var(--wa-form-control-activated-color);
        border-color: var(--wa-form-control-activated-color);
      }
      wa-radio::part(label) {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-3xs);
      }
      .hint {
        color: var(--wa-color-text-quiet);
        font-size: var(--wa-font-size-s);
        line-height: var(--wa-line-height-normal);
      }
    `,
  ];

  private async _choose(event: Event): Promise<void> {
    const value = (event.target as HTMLInputElement).value;
    if (!this._api || !isSensitivity(value) || value === this._settings?.sensitivity)
      return;
    this._saving = true;
    try {
      await this._api.setSensitivity(value);
      notifySuccess(
        this._localize("sensitivity.saved", {
          name: this._localize(`sensitivity.${value}`),
        })
      );
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
      // The choice goes back to what the server says.
      this.requestUpdate();
    } finally {
      this._saving = false;
    }
  }

  protected render() {
    const settings = this._settings;
    if (!settings?.adjustable) return nothing;
    const l = this._localize;
    const steps = settings.sensitivities.filter(isSensitivity);
    return html`<section class="card">
      <h2>${l("sensitivity.heading")}</h2>
      <p>${l("sensitivity.intro")}</p>
      <wa-radio-group
        label=${l("sensitivity.label")}
        name="sensitivity"
        .value=${live(settings.sensitivity)}
        ?disabled=${this._saving}
        @change=${(event: Event) => void this._choose(event)}
      >
        ${steps.map(
          (step: Sensitivity) =>
            html`<wa-radio value=${step}>
              <span>${l(`sensitivity.${step}`)}</span>
              <span class="hint">${l(`sensitivity.${step}_hint`)}</span>
            </wa-radio>`
        )}
      </wa-radio-group>
    </section>`;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-sensitivity": VoiceSensitivity;
  }
}
