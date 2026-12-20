/**
 * The Settings page: how the app verifies wake words, the app's sensitivity,
 * then each wake word's own sensitivity, confusables and (under Advanced)
 * pronunciations. An app with no wake words to verify has nothing to set.
 */
import { consume } from "@lit/context";
import { css, html, LitElement, nothing } from "lit";
import { customElement, state } from "lit/decorators.js";

import type { SettingsState } from "../../api/types.js";
import type { LocalizeFunc } from "../../common/localize.js";
import { localizeContext, settingsContext } from "../../context/index.js";
import { emptyStateStyles } from "../../styles/empty-state.js";
import { voiceStyles } from "../../styles/shared.js";

import "./voice-sensitivity.js";
import "./voice-wake-words.js";

@customElement("voice-settings")
export class VoiceSettings extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: settingsContext, subscribe: true })
  @state()
  private _settings: SettingsState | null = null;

  static styles = [
    voiceStyles,
    emptyStateStyles,
    css`
      :host {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-l);
      }
    `,
  ];

  protected render() {
    const settings = this._settings;
    if (!settings) return nothing;
    if (!settings.adjustable) {
      return html`<p class="empty-message empty-message--dashed">
        ${this._localize("settings.nothing")}
      </p>`;
    }
    return html`<voice-sensitivity></voice-sensitivity>
      <voice-wake-words></voice-wake-words>`;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-settings": VoiceSettings;
  }
}
