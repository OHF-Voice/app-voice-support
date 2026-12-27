/**
 * What the shell provides and components consume, as the ESPHome Device
 * Builder shares its API, localize and dark mode: Lit context, not
 * singletons, so every consumer picks up a reconnect for free.
 */
import { createContext } from "@lit/context";

import type {
  Recording,
  SettingsState,
  WakeDebugState,
  WakeWordsState,
} from "../api/types.js";
import type { VoiceApi } from "../api/voice-api.js";
import type { LocalizeFunc } from "../common/localize.js";

export const apiContext = createContext<VoiceApi>(Symbol("voice-api"));

export const localizeContext = createContext<LocalizeFunc>(Symbol("voice-localize"));

export const darkModeContext = createContext<boolean>(Symbol("voice-dark-mode"));

/** Debug mode as the server last said: whether it is on, and what it kept,
 * newest first. Null until the server has said. */
export interface WakeDebugView {
  state: WakeDebugState;
  recordings: Recording[];
}

export const wakeDebugContext = createContext<WakeDebugView | null>(
  Symbol("voice-wake-debug")
);

/** The settings as the server last said; null until it has, and for a
 * server too old to have any. */
export const settingsContext = createContext<SettingsState | null>(
  Symbol("voice-settings")
);

/** The wake words as the server last said, to edit; null until it has, and
 * for a server with none to edit. */
export const wakeWordsContext = createContext<WakeWordsState | null>(
  Symbol("voice-wake-words")
);
