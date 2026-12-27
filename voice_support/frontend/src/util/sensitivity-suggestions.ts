/**
 * What each sensitivity would have made of the recordings a person tagged,
 * per wake word, and the one to use when another gets clearly more of them
 * right (``wake_debug.suggest_sensitivity``). The server works it out; asked
 * again whenever the tags or the sensitivities change. Shared by the Debug
 * page's card and each wake word on the Settings page.
 */
import type { ReactiveController, ReactiveControllerHost } from "lit";

import type {
  Recording,
  Sensitivity,
  SensitivitySuggestion,
  SettingsState,
} from "../api/types.js";
import type { VoiceApi } from "../api/voice-api.js";
import { suggestionKey } from "./recordings.js";

/** Tagging several in a row asks once. */
const ASK_AFTER_MS = 300;

/** What the suggestions are worked out from, read at every update. */
export interface SuggestionSources {
  api?: VoiceApi;
  recordings?: readonly Recording[];
  settings: SettingsState | null;
}

export class SensitivitySuggestions implements ReactiveController {
  /** The latest the server sent; empty with nothing tagged. */
  reports: SensitivitySuggestion[] = [];

  private _asked: string | null = null;
  private _timer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly _host: ReactiveControllerHost,
    private readonly _sources: () => SuggestionSources
  ) {
    _host.addController(this);
  }

  /** The suggestion for one wake word, if anything of it is tagged. */
  forWakeWord(id: string): SensitivitySuggestion | null {
    return this.reports.find((r) => r.wake_word_id === id && r.tagged > 0) ?? null;
  }

  hostUpdated(): void {
    const { api, recordings, settings } = this._sources();
    const key = suggestionKey(recordings, settings);
    if (key === this._asked || !api) return;
    this._asked = key;
    if (this._timer !== null) clearTimeout(this._timer);
    this._timer = setTimeout(() => {
      this._timer = null;
      void this._ask(key);
    }, ASK_AFTER_MS);
  }

  hostDisconnected(): void {
    if (this._timer !== null) clearTimeout(this._timer);
    this._timer = null;
    this._asked = null;
  }

  private async _ask(key: string): Promise<void> {
    const { api, recordings } = this._sources();
    if (!api) return;
    if (!recordings?.some((r) => r.tag !== null)) {
      this._set([]);
      return;
    }
    try {
      const reports = await api.suggestSensitivity();
      // A later change has asked again meanwhile.
      if (key === this._asked) this._set(reports);
    } catch {
      // A server without settings, or a connection that dropped: asked
      // again with the next change.
      if (key === this._asked) this._asked = null;
    }
  }

  private _set(reports: SensitivitySuggestion[]): void {
    this.reports = reports;
    this._host.requestUpdate();
  }
}

/** What to set a wake word's own sensitivity to, to use a suggestion: the
 * app's own, followed again rather than copied, is ``null``. */
export function ownSensitivity(
  suggested: Sensitivity,
  settings: SettingsState | null
): Sensitivity | null {
  return suggested === settings?.sensitivity ? null : suggested;
}
