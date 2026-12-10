/**
 * How the page writes what the server sends: sizes, times, satellites, and
 * why a wake word was answered as it was.
 */
import type { Recording, Sensitivity } from "../api/types.js";
import type { LocalizeFunc } from "../common/localize.js";
import { answeredBy } from "./recordings.js";

export function formatBytes(bytes: number, locale?: string): string {
  const units = ["byte", "kilobyte", "megabyte", "gigabyte"] as const;
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit++;
  }
  return new Intl.NumberFormat(locale, {
    style: "unit",
    unit: units[unit],
    unitDisplay: "short",
    maximumFractionDigits: unit === 0 ? 0 : 1,
  }).format(value);
}

/** When it was heard, to the second: the date only when it was not today. */
export function formatHeard(
  iso: string,
  now: Date = new Date(),
  locale?: string
): string {
  const when = new Date(iso);
  const today = when.toDateString() === now.toDateString();
  return when.toLocaleString(locale, {
    ...(today ? {} : { month: "short", day: "numeric" }),
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatFull(iso: string, locale?: string): string {
  return new Date(iso).toLocaleString(locale, {
    dateStyle: "medium",
    timeStyle: "medium",
  });
}

/** An entity id, less its domain: ``assist_satellite.kitchen`` is
 * ``kitchen``. */
export function satelliteLabel(id: string | null, localize: LocalizeFunc): string {
  if (!id) return localize("recording.unknown_satellite");
  return id.replace(/^[^.]+\./, "");
}

const SENSITIVITIES = new Set<string>(["fewer_false_wakes", "balanced", "fewer_misses"]);

/** One this page has words for; a newer server's is left out. */
export function isSensitivity(value: unknown): value is Sensitivity {
  return typeof value === "string" && SENSITIVITIES.has(value);
}

const KNOWN_REASONS = new Set([
  "prefix",
  "last",
  "no_alignment",
  "answered_elsewhere",
  "refused_elsewhere",
  "overturned_prefix",
  "overturned_last",
  "overturned_confusable",
  "vetoed",
  "timeout",
  "error",
  "no_more_audio",
  "unknown_wake_word",
  "no_verifier",
]);

/** Why it was answered as it was, in words; null when there is nothing to
 * say (an ordinary acceptance). */
export function reasonText(recording: Recording, localize: LocalizeFunc): string | null {
  if (recording.outcome === "unanswered") return localize("reason.unanswered");
  const reason = recording.reason;
  if (!reason) return null;
  if (reason === "answered_elsewhere") {
    // Who answered, and what this satellite's own verifier made of it.
    const by = answeredBy(recording);
    const verdict = recording.verdict;
    const here =
      verdict === null
        ? "reason.not_checked_here"
        : verdict.accepted
          ? "reason.accepted_here"
          : "reason.refused_here";
    return `${
      by
        ? localize("reason.answered_by", { satellite: satelliteLabel(by, localize) })
        : localize("reason.answered_elsewhere")
    } · ${localize(here)}`;
  }
  if (reason === "confusable") {
    const word = recording.verdict?.confusable;
    return word
      ? localize("reason.confusable", { word })
      : localize("reason.confusable_unnamed");
  }
  return KNOWN_REASONS.has(reason) ? localize(`reason.${reason}`) : reason;
}

const HEARD_STATES = new Set([
  "waiting",
  "verifying",
  "accepted",
  "refused",
  "lost",
  "gone",
]);

/** What became of another satellite's run of the same wake word. */
export function heardState(state: string, localize: LocalizeFunc): string {
  return HEARD_STATES.has(state) ? localize(`detail.heard_state.${state}`) : state;
}

/** A score to two places, or a dash. */
export function score(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(2) : "—";
}
