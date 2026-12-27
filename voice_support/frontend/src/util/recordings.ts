/**
 * What the page works out from the recordings: whether the verifier got one
 * right, which recordings are one wake word heard by several satellites,
 * which wake words a filter keeps, the counts above the list, and the marks
 * drawn on a recording's waveform. No DOM: tested on its own.
 */
import type { Recording, SettingsState } from "../api/types.js";

/** A person's tag held against the verifier's verdict. */
export type Judgment =
  /** Nobody has listened yet. */
  | "untagged"
  /** The verifier said what the person did. */
  | "agrees"
  /** The verifier accepted what was not the wake word. */
  | "false_wake"
  /** The verifier refused the wake word. */
  | "missed"
  /** The verifier never judged it (another satellite answered, the run ended
   * first), or the app accepted it without judging (a timeout, an error). */
  | "no_verdict";

/** Verdicts the app made up rather than the verifier: it fails open. */
const FAILED_OPEN = new Set([
  "timeout",
  "error",
  "no_more_audio",
  "unknown_wake_word",
  "no_verifier",
]);

export function judge(recording: Recording): Judgment {
  if (recording.tag === null) return "untagged";
  const verdict = recording.verdict;
  if (verdict === null || FAILED_OPEN.has(verdict.reason ?? "")) return "no_verdict";
  const wasWakeWord = recording.tag === "wake_word";
  if (verdict.accepted === wasWakeWord) return "agrees";
  return verdict.accepted ? "false_wake" : "missed";
}

/** What a run was told, as the page shows it. A run another satellite
 * answered for was told "rejected", but its wake word was answered. */
export type Answer = "accepted" | "elsewhere" | "rejected" | "unanswered";

export function answerOf(recording: Recording): Answer {
  if (recording.outcome === "rejected" && recording.reason === "answered_elsewhere") {
    return "elsewhere";
  }
  return recording.outcome;
}

/** The satellite that answered a wake word, when the run knows it. */
export function answeredBy(recording: Recording): string | null {
  return recording.satellites?.find((heard) => heard.answered)?.satellite ?? null;
}

/**
 * One wake word: every satellite's recording of it. Runs that heard the
 * same wake word share an ``utterance``; a run never compared with another
 * is a wake word of its own.
 */
export interface WakeWord {
  /** The utterance, or the recording when it has none. */
  id: string;
  /** The recording that decided what became of it: the satellite that
   * answered; else the clearest one the verifier judged; else the clearest. */
  lead: Recording;
  /** The rest, in the order they arrived. */
  others: Recording[];
  /** Whether a satellite answered it, the lead's satellite or another. */
  answered: boolean;
  /** Some recording is tagged differently from the lead. */
  mixed: boolean;
}

function decided(recording: Recording): number {
  const answer = answerOf(recording);
  if (answer === "accepted") return 2;
  return recording.verdict !== null ? 1 : 0;
}

/** Whether ``a`` should lead rather than ``b``. */
function leads(a: Recording, b: Recording): boolean {
  if (decided(a) !== decided(b)) return decided(a) > decided(b);
  const clarity = (r: Recording) => r.clarity_db ?? Number.NEGATIVE_INFINITY;
  if (clarity(a) !== clarity(b)) return clarity(a) > clarity(b);
  return a.id < b.id;
}

/** The wake words in ``recordings``, newest first. */
export function group(recordings: readonly Recording[]): WakeWord[] {
  const byId = new Map<string, Recording[]>();
  for (const recording of recordings) {
    const id = recording.utterance ?? recording.id;
    const members = byId.get(id);
    if (members) members.push(recording);
    else byId.set(id, [recording]);
  }
  const wakeWords: WakeWord[] = [];
  for (const [id, members] of byId) {
    members.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    const lead = members.reduce((best, r) => (leads(r, best) ? r : best));
    wakeWords.push({
      id,
      lead,
      others: members.filter((r) => r !== lead),
      answered: members.some((r) => {
        const answer = answerOf(r);
        return answer === "accepted" || answer === "elsewhere";
      }),
      mixed: members.some((r) => r.tag !== lead.tag),
    });
  }
  // By when it was heard: its first recording.
  const first = (w: WakeWord) =>
    w.others.length && w.others[0].id < w.lead.id ? w.others[0].id : w.lead.id;
  return wakeWords.sort((a, b) =>
    first(a) < first(b) ? 1 : first(a) > first(b) ? -1 : 0
  );
}

export function members(wakeWord: WakeWord): Recording[] {
  return [wakeWord.lead, ...wakeWord.others];
}

export type OutcomeFilter = "all" | "accepted" | "rejected";
export type TagFilter = "all" | "untagged" | "wake_word" | "not_wake_word" | "wrong";

export interface Filters {
  outcome: OutcomeFilter;
  tag: TagFilter;
  /** null: every one. */
  satellite: string | null;
  wakeWord: string | null;
}

export const NO_FILTERS: Filters = {
  outcome: "all",
  tag: "all",
  satellite: null,
  wakeWord: null,
};

function wrong(recording: Recording): boolean {
  const judgment = judge(recording);
  return judgment === "false_wake" || judgment === "missed";
}

/** Whether a filter keeps a wake word. Its answer and tag are the lead's,
 * as the row shows them; a satellite filter keeps it if that satellite
 * heard it at all. */
export function matches(wakeWord: WakeWord, filters: Filters): boolean {
  const lead = wakeWord.lead;
  if (filters.outcome === "accepted" && !wakeWord.answered) return false;
  // Unanswered goes with rejected: neither was let through.
  if (filters.outcome === "rejected" && wakeWord.answered) return false;
  if (
    filters.satellite !== null &&
    !members(wakeWord).some((r) => r.satellite_id === filters.satellite)
  ) {
    return false;
  }
  if (filters.wakeWord !== null && lead.wake_word_id !== filters.wakeWord) return false;
  switch (filters.tag) {
    case "all":
      return true;
    case "untagged":
      return lead.tag === null;
    case "wrong":
      return wrong(lead);
    default:
      return lead.tag === filters.tag;
  }
}

export interface Counts {
  total: number;
  accepted: number;
  rejected: number;
  tagged: number;
  falseWakes: number;
  missed: number;
}

/** The counts above the list, in wake words. */
export function count(wakeWords: readonly WakeWord[]): Counts {
  const counts: Counts = {
    total: wakeWords.length,
    accepted: 0,
    rejected: 0,
    tagged: 0,
    falseWakes: 0,
    missed: 0,
  };
  for (const wakeWord of wakeWords) {
    if (wakeWord.answered) counts.accepted++;
    else counts.rejected++;
    if (wakeWord.lead.tag !== null) counts.tagged++;
    const judgment = judge(wakeWord.lead);
    if (judgment === "false_wake") counts.falseWakes++;
    else if (judgment === "missed") counts.missed++;
  }
  return counts;
}

/** The distinct values of one field, sorted, for a filter's choices. */
export function distinct(
  recordings: readonly Recording[],
  field: "satellite_id" | "wake_word_id"
): string[] {
  const values = new Set<string>();
  for (const recording of recordings) {
    const value = recording[field];
    if (value) values.add(value);
  }
  return [...values].sort();
}

/** Newest first, as the server sends them, with one added or changed. */
export function upsert(
  recordings: readonly Recording[],
  recording: Recording
): Recording[] {
  const others = recordings.filter((r) => r.id !== recording.id);
  return [recording, ...others].sort((a, b) => (a.id < b.id ? 1 : a.id > b.id ? -1 : 0));
}

export type MarkKind = "detection" | "boundary" | "kaldi" | "placed";

export interface Mark {
  kind: MarkKind;
  /** Seconds into the WAV. */
  at: number;
}

export interface Span {
  /** Seconds into the WAV. */
  start: number;
  end: number;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Where, in the WAV, the satellite's detector fired, where Home Assistant
 * was told the wake word ends, and where Kaldi and Parakeet put its end; and
 * the stretch Kaldi aligned the wake phrase to. Every time the server sends
 * is from the start of the run; the WAV starts ``audio.start_ms`` into it.
 */
export function waveformMarks(recording: Recording): {
  marks: Mark[];
  aligned: Span | null;
} {
  const offset = recording.audio.start_ms;
  const toWav = (runMs: number) => (runMs - offset) / 1000;
  const marks: Mark[] = [{ kind: "detection", at: toWav(recording.detection_ms) }];
  const detail = recording.verdict?.detail ?? {};

  const kaldiEnd = num(detail.split_ms);
  if (kaldiEnd !== null) marks.push({ kind: "kaldi", at: toWav(kaldiEnd) });
  const placed = num(detail.placed_ms);
  if (placed !== null) marks.push({ kind: "placed", at: toWav(placed) });
  if (recording.boundary_ms !== null && recording.boundary_ms !== placed) {
    marks.push({ kind: "boundary", at: toWav(recording.boundary_ms) });
  }

  // Kaldi's times are from the start of the window it decoded, which is
  // ``offset_ms`` into the run (absent when it is the run's start).
  let aligned: Span | null = null;
  const wakeStart = num(detail.wake_start);
  if (wakeStart !== null && kaldiEnd !== null) {
    const windowStart = num(detail.offset_ms) ?? 0;
    aligned = { start: toWav(windowStart + wakeStart * 1000), end: toWav(kaldiEnd) };
  }
  return { marks, aligned };
}

/** What the Debug page's sensitivity suggestion depends on: the tags, and
 * every sensitivity. Asked for again whenever this changes. */
export function suggestionKey(
  recordings: readonly Recording[] | undefined,
  settings: SettingsState | null
): string {
  const tags = (recordings ?? [])
    .filter((r) => r.tag !== null)
    .map((r) => `${r.id}:${r.tag}`)
    .sort()
    .join(",");
  const sensitivities = settings
    ? [
        settings.sensitivity,
        ...settings.wake_words.map((w) => `${w.id}=${w.sensitivity}`),
      ]
    : [];
  return `${tags}|${sensitivities.join(",")}`;
}
