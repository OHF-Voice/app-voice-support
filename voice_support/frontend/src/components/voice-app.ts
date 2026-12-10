/**
 * The page's shell: connects to the server, keeps what it last said about
 * the settings and debug mode, and provides what every component consumes
 * (the API, localize, light or dark, the settings, debug mode).
 */
import { provide } from "@lit/context";
import { mdiAccountVoice } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import { customElement, state } from "lit/decorators.js";
import toast from "sonner-js";

import "@home-assistant/webawesome/dist/components/icon/icon.js";
import "@home-assistant/webawesome/dist/components/spinner/spinner.js";

import type { Recording, SettingsState, WakeDebugState } from "../api/types.js";
import { VoiceApi } from "../api/voice-api.js";
import { activeLocale, type LocalizeFunc, makeLocalize } from "../common/localize.js";
import {
  apiContext,
  darkModeContext,
  localizeContext,
  settingsContext,
  type WakeDebugView,
  wakeDebugContext,
} from "../context/index.js";
import { voiceStyles } from "../styles/shared.js";
import { applyDarkMode, prefersDark, watchDarkMode } from "../util/dark-mode.js";
import { upsert } from "../util/recordings.js";
import { registerMdiIcons } from "../util/register-icons.js";

import "./voice-sensitivity.js";
import "./wake-debug/voice-wake-debug.js";

registerMdiIcons({ "account-voice": mdiAccountVoice });

@customElement("voice-app")
export class VoiceApp extends LitElement {
  @provide({ context: apiContext })
  api = new VoiceApi();

  @provide({ context: localizeContext })
  @state()
  private _localize: LocalizeFunc = makeLocalize(activeLocale());

  @provide({ context: darkModeContext })
  @state()
  private _dark = prefersDark();

  @provide({ context: wakeDebugContext })
  @state()
  private _wakeDebug: WakeDebugView | null = null;

  @provide({ context: settingsContext })
  @state()
  private _settings: SettingsState | null = null;

  @state() private _connected = false;
  /** What the server said it is, once it has. */
  @state() private _version: string | null = null;
  @state() private _everConnected = false;

  private _stopWatchingDarkMode?: () => void;

  static styles = [
    voiceStyles,
    css`
      :host {
        display: block;
        min-height: 100vh;
        background: var(--wa-color-surface-default);
        color: var(--wa-color-text-normal);
      }
      header {
        display: flex;
        align-items: center;
        gap: var(--wa-space-s);
        height: var(--voice-header-height, 56px);
        padding: 0 var(--wa-space-m);
        background: var(--voice-primary);
        color: var(--voice-on-primary);
        font-size: var(--wa-font-size-l);
        font-weight: var(--wa-font-weight-semibold);
      }
      header wa-icon {
        font-size: 1.5rem;
      }
      header .version {
        margin-inline-start: auto;
        font-size: var(--wa-font-size-s);
        font-weight: var(--wa-font-weight-normal);
        opacity: 0.8;
      }
      main {
        max-width: 960px;
        margin: 0 auto;
        padding: var(--wa-space-l) 16px;
        box-sizing: border-box;
      }
      .connecting {
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: var(--wa-space-m);
        padding: var(--wa-space-3xl) 0;
        color: var(--wa-color-text-quiet);
      }
      .connecting wa-spinner {
        font-size: 2rem;
      }
      .reconnect-pill {
        position: fixed;
        top: calc(var(--voice-header-height, 56px) + var(--wa-space-s));
        left: 50%;
        transform: translateX(-50%);
        padding: var(--wa-space-2xs) var(--wa-space-m);
        border-radius: var(--wa-border-radius-pill);
        background: var(--wa-color-surface-raised);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        box-shadow: var(--wa-shadow-m);
        font-size: var(--wa-font-size-s);
        display: flex;
        align-items: center;
        gap: var(--wa-space-xs);
        z-index: 10;
      }
    `,
  ];

  connectedCallback(): void {
    super.connectedCallback();
    applyDarkMode(this._dark);
    this._stopWatchingDarkMode = watchDarkMode((dark) => {
      this._dark = dark;
      applyDarkMode(dark);
    });
    toast.config({
      toastOptions: {
        position: "bottom-right",
        richColors: true,
        duration: 4000,
        closeButton: true,
      },
    });
    this.api.onConnected = (info) => {
      this._connected = true;
      this._version = info.server_version;
      this._everConnected = true;
      void this._subscribe();
    };
    this.api.onDisconnected = () => {
      this._connected = false;
    };
    this.api.connect();
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    this._stopWatchingDarkMode?.();
    this.api.disconnect();
  }

  private async _subscribe(): Promise<void> {
    // What arrives before the state does is folded in once it has.
    let state: WakeDebugState | null = null;
    let recordings: Recording[] = [];
    try {
      await this.api.subscribe((event, data) => {
        switch (event) {
          case "settings/state":
            this._settings = data as SettingsState;
            return;
          case "wake_debug/state":
            state = data as WakeDebugState;
            break;
          case "wake_debug/recordings":
            recordings = data as Recording[];
            break;
          case "wake_debug/recording":
            recordings = upsert(recordings, data as Recording);
            break;
          case "wake_debug/removed": {
            const removed = new Set(data as string[]);
            recordings = recordings.filter((r) => !removed.has(r.id));
            break;
          }
          default:
            return;
        }
        if (state) this._wakeDebug = { state, recordings };
      });
    } catch (err) {
      console.error("Cannot subscribe", err);
    }
  }

  protected render() {
    return html`
      <header>
        <wa-icon library="mdi" name="account-voice"></wa-icon>
        <span>${this._localize("layout.title")}</span>
        ${
          this._version
            ? html`<span class="version">
                ${this._localize("layout.version", { version: this._version })}
              </span>`
            : nothing
        }
      </header>
      <main>
        ${
          this._wakeDebug === null
            ? html`<div class="connecting" role="status">
                <wa-spinner></wa-spinner>${this._localize("layout.connecting")}
              </div>`
            : html`${
                  this._settings?.adjustable
                    ? html`<voice-sensitivity></voice-sensitivity>`
                    : nothing
                }<voice-wake-debug></voice-wake-debug>`
        }
      </main>
      ${
        this._everConnected && !this._connected
          ? html`<div class="reconnect-pill" role="status">
              <wa-spinner></wa-spinner>${this._localize("layout.reconnecting")}
            </div>`
          : nothing
      }
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-app": VoiceApp;
  }
}
