/**
 * What the page and its server say to each other over ``/ws``: the ESPHome
 * Device Builder's message shapes, and debug mode's own data. The server
 * side is ``voice/ui/server.py`` and ``voice/wake_debug.py``; the two ship
 * together, so there is no version to negotiate.
 */

export interface CommandMessage {
  command: string;
  message_id: string;
  args?: Record<string, unknown>;
}

export interface ResultMessage {
  message_id: string;
  result: unknown;
}

export interface ErrorMessage {
  message_id: string | null;
  error_code: string;
  details?: string;
}

export interface EventMessage {
  message_id: string;
  event: string;
  data: unknown;
}

export interface ServerInfoMessage {
  server_version: string;
  /** The Home Assistant user looking, when ingress said who. */
  user_id: string | null;
  user_name: string | null;
  requires_auth: boolean;
}

export type SubscriptionCallback = (event: string, data: unknown) => void;

// ----------------------------------------------------------------------
// Debug mode

export interface WakeDebugState {
  /** Wake words are being kept. */
  enabled: boolean;
  /** Recordings kept at most; past it the oldest untagged one goes. */
  limit: number;
  count: number;
  bytes: number;
}

/** How readily a close call is let through (``verify.SENSITIVITIES``). */
export type Sensitivity = "fewer_false_wakes" | "balanced" | "fewer_misses";

/** A wake word and the sensitivity it was given of its own. */
export interface WakeWordSensitivity {
  id: string;
  phrase: string;
  /** ``null``: the app's. */
  sensitivity: Sensitivity | null;
}

/** What one sensitivity would have made of the tagged recordings. */
export interface SensitivityOutcome {
  right: number;
  false_wakes: number;
  missed: number;
}

/** One wake word's tagged recordings, judged again at each sensitivity from
 * the scores kept with them (``wake_debug.suggest_sensitivity``). A wake word
 * several satellites heard counts once. */
export interface SensitivitySuggestion {
  wake_word_id: string;
  phrase: string;
  tagged: number;
  /** Of ``tagged``, those whose verdict could be judged again. */
  checked: number;
  /** Kept by an older version, or never decoded. */
  skipped: number;
  /** Of ``checked``, tagged ``wake_word``. */
  wake_words: number;
  not_wake_words: number;
  current: Sensitivity;
  steps: Record<Sensitivity, SensitivityOutcome>;
  /** Another sensitivity that gets clearly more right; ``null`` for none. */
  suggested: Sensitivity | null;
  /** Of each tag, the fewest a suggestion is made from. */
  min_each: number;
}

export interface SettingsState {
  /** The app's: every wake word's but one given its own. */
  sensitivity: Sensitivity;
  /** In order, from fewest false wakes to fewest misses. */
  sensitivities: Sensitivity[];
  /** False when the app has no wake words to verify, so nothing to tune. */
  adjustable: boolean;
  wake_words: WakeWordSensitivity[];
}

// ----------------------------------------------------------------------
// Wake words: confusables, pronunciations, and the second opinion's words
// (``wake_editor.py``)

/** Changes to one list wake.yaml gives: entries taken out (by their text)
 * and entries added after the rest. */
export interface ListEdit {
  added: string[];
  removed: string[];
}

/** A person's changes to one wake word, as the server keeps them. */
export interface WakeWordEdit {
  confusables?: ListEdit;
  /** By word. */
  pronunciations?: Record<string, ListEdit>;
  /** How Parakeet spells the wake word. */
  spellings?: ListEdit;
  /** Parakeet's rivals for it. */
  rivals?: ListEdit;
}

export interface ConfusableView {
  text: string;
  /** In wake.yaml, as against added here. */
  shipped: boolean;
  /** Shipped, and taken out. */
  removed: boolean;
}

/** The words of Parakeet's second opinion on a wake word. */
export interface SecondOpinionView {
  /** How Parakeet spells the wake word: the first one in use is the one
   * its second opinion scores; all of them place where the wake word ends. */
  spellings: ConfusableView[];
  /** Near misses that keep a refusal the score alone would overturn. */
  rivals: ConfusableView[];
}

export interface PronunciationView {
  /** Space-separated phonemes, e.g. ``n ˈæ b u``. */
  phonemes: string;
  /** From wake.yaml or the model's lexicon, as against added here. */
  shipped: boolean;
  removed: boolean;
}

export interface WordView {
  word: string;
  /** A word of the wake phrase, rather than one a confusable needed. */
  in_phrase: boolean;
  pronunciations: PronunciationView[];
}

export interface WakeWordView {
  id: string;
  phrase: string;
  /** Some edit of it is in use. */
  edited: boolean;
  /** An edit of it is being built. */
  building: boolean;
  /** Why its saved edit is not in use, when it is not. */
  error: string | null;
  confusables: ConfusableView[];
  words: WordView[];
  /** ``null``: Parakeet gives no second opinion on it. */
  second_opinion: SecondOpinionView | null;
  edit: WakeWordEdit;
}

/** One sound a pronunciation may use, and how it is said in a word. */
export interface PhonemeView {
  /** The sound and its stressed forms, e.g. ``["ɑ", "ˈɑ", "ˌɑ"]``. */
  symbols: string[];
  /** A common word with the sound, when there is one. */
  example: string | null;
  /** How the model's lexicon says ``example``, e.g. ``h ˈɑ t``. */
  pronunciation: string | null;
}

export interface WakeWordsState {
  /** False when this install cannot build graphs, or keep edits. */
  editable: boolean;
  /** Every sound a pronunciation may use, in the model's order. */
  phonemes: PhonemeView[];
  wake_words: WakeWordView[];
}

/** One word of a phrase, and how the wake word would say it; none for a
 * word that needs a pronunciation given. */
export interface LookedUpWord {
  word: string;
  pronunciations: string[];
}

/** What a person says a recording holds; null until someone has listened. */
export type Tag = "wake_word" | "not_wake_word";

/** What Home Assistant was told. ``unanswered``: the run ended first. */
export type Outcome = "accepted" | "rejected" | "unanswered";

export interface RecordingVerdict {
  accepted: boolean;
  reason: string | null;
  confusable: string | null;
  wake_word_audio_ms: number | null;
  /** The verifier's scores and timings: Kaldi's ``lr_prefix``, ``lr_last``,
   * ``confusable_margin``, ``wake_start``, ``split_ms``, ``offset_ms``;
   * Parakeet's ``placed_ms`` and ``second_opinion``. Free-form. */
  detail: Record<string, unknown>;
}

export interface HeardBy {
  satellite: string;
  clarity_db: number | null;
  /** After the first satellite that heard it. */
  after_ms: number;
  /** waiting, verifying, accepted, refused, lost or gone. */
  state: string;
  answered: boolean;
}

/** The machine the app and Home Assistant run on, from the Supervisor. */
export interface ServerInfo {
  /** The board or image: ``green``, ``raspberrypi5-64``, ``generic-x86-64``. */
  machine: string | null;
  arch: string | null;
  operating_system: string | null;
}

/** The satellite as Home Assistant's device registry has it. */
export interface SatelliteDevice {
  manufacturer: string | null;
  model: string | null;
  model_id: string | null;
  /** Its firmware. */
  sw_version: string | null;
  hw_version: string | null;
}

export interface Recording {
  id: string;
  /** ISO 8601, UTC. */
  time: string;
  satellite_id: string | null;
  wake_word: string;
  wake_word_id: string;
  /** Where the satellite's detector fired. Every ``*_ms`` is from the start
   * of the run, not of the WAV, which starts ``audio.start_ms`` into it. */
  detection_ms: number;
  silence_seconds: number | null;
  outcome: Outcome;
  reason: string | null;
  /** Where Home Assistant was told the wake word ends. */
  boundary_ms: number | null;
  /** How long the app took to answer. */
  answer_ms: number | null;
  /** Null when the verifier never decoded it. */
  verdict: RecordingVerdict | null;
  clarity_db: number | null;
  /** Shared by every recording of one wake word heard by several
   * satellites; null when it was never compared with another, and missing
   * from recordings kept before it was. */
  utterance?: string | null;
  satellites: HeardBy[] | null;
  verifier: Record<string, unknown>;
  /** This app's version when it heard it; missing from recordings kept by
   * older versions, as are the three below. */
  app_version?: string | null;
  /** The three below are null when the app could not ask Home Assistant:
   * outside an app the Supervisor installed. */
  home_assistant_version?: string | null;
  server?: ServerInfo | null;
  satellite_device?: SatelliteDevice | null;
  audio: {
    start_ms: number;
    duration_ms: number;
    sample_rate: number;
    bytes: number;
    /** The loudest stretch and the quietest, in dB of full scale; missing
     * from recordings kept before they were measured. */
    level_db?: number | null;
    background_db?: number | null;
  };
  tag: Tag | null;
  tagged_at: string | null;
}
