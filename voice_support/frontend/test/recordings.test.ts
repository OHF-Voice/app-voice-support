import { describe, expect, it } from "vitest";

import type { Recording, SettingsState } from "../src/api/types.js";
import { makeLocalize } from "../src/common/localize.js";
import { reasonText } from "../src/util/format.js";
import {
  answerOf,
  count,
  distinct,
  group,
  judge,
  matches,
  members,
  NO_FILTERS,
  suggestionKey,
  upsert,
  waveformMarks,
} from "../src/util/recordings.js";

const localize = makeLocalize("en");

let serial = 0;

function recording(overrides: Partial<Recording> = {}): Recording {
  serial++;
  return {
    id: `20261205-1430${String(serial).padStart(2, "0")}-000-abcd`,
    time: "2026-12-05T14:30:12.345Z",
    satellite_id: "assist_satellite.kitchen",
    wake_word: "okay nabu",
    wake_word_id: "okay_nabu",
    detection_ms: 1800,
    silence_seconds: 0.7,
    outcome: "accepted",
    reason: null,
    boundary_ms: 1760,
    answer_ms: 412,
    verdict: {
      accepted: true,
      reason: null,
      confusable: null,
      wake_word_audio_ms: 1760,
      detail: {},
    },
    clarity_db: 12.1,
    satellites: null,
    verifier: { name: "kaldi" },
    audio: { start_ms: 0, duration_ms: 2800, sample_rate: 16000, bytes: 89644 },
    tag: null,
    tagged_at: null,
    ...overrides,
  };
}

const refused = (overrides: Partial<Recording> = {}) =>
  recording({
    outcome: "rejected",
    reason: "last",
    boundary_ms: null,
    verdict: {
      accepted: false,
      reason: "last",
      confusable: null,
      wake_word_audio_ms: null,
      detail: {},
    },
    ...overrides,
  });

describe("judge", () => {
  it("waits for a tag", () => {
    expect(judge(recording())).toBe("untagged");
  });

  it("holds the tag against the verifier", () => {
    expect(judge(recording({ tag: "wake_word" }))).toBe("agrees");
    expect(judge(recording({ tag: "not_wake_word" }))).toBe("false_wake");
    expect(judge(refused({ tag: "wake_word" }))).toBe("missed");
    expect(judge(refused({ tag: "not_wake_word" }))).toBe("agrees");
  });

  it("does not blame the verifier for what it never judged", () => {
    // Another satellite answered before it was decoded
    expect(
      judge(refused({ tag: "wake_word", reason: "answered_elsewhere", verdict: null }))
    ).toBe("no_verdict");
    // Accepted because verifying timed out
    expect(
      judge(
        recording({
          tag: "not_wake_word",
          reason: "timeout",
          verdict: {
            accepted: true,
            reason: "timeout",
            confusable: null,
            wake_word_audio_ms: null,
            detail: {},
          },
        })
      )
    ).toBe("no_verdict");
    // Accepted unchecked: the app has no verifier for this wake word
    expect(
      judge(
        recording({ tag: "not_wake_word", reason: "unknown_wake_word", verdict: null })
      )
    ).toBe("no_verdict");
  });

  it("goes by the verifier, not by whether the satellite answered", () => {
    // The verifier accepted it; a nearer satellite answered instead
    const elsewhere = recording({
      outcome: "rejected",
      reason: "answered_elsewhere",
      tag: "wake_word",
    });
    expect(judge(elsewhere)).toBe("agrees");
  });
});

describe("filters and counts", () => {
  const all = [
    recording({ tag: "wake_word" }),
    recording({ tag: "not_wake_word", satellite_id: "assist_satellite.hall" }),
    refused({ tag: "wake_word", wake_word_id: "hey_jarvis" }),
    refused(),
    recording({ outcome: "unanswered", verdict: null, boundary_ms: null }),
  ];
  // Each heard by one satellite: a wake word each
  const wakeWords = group(all);

  it("counts what the summary shows", () => {
    expect(count(wakeWords)).toEqual({
      total: 5,
      accepted: 2,
      rejected: 3,
      tagged: 3,
      falseWakes: 1,
      missed: 1,
    });
  });

  it("filters by answer, with no answer among the rejected", () => {
    expect(
      wakeWords.filter((w) => matches(w, { ...NO_FILTERS, outcome: "accepted" }))
    ).toHaveLength(2);
    expect(
      wakeWords.filter((w) => matches(w, { ...NO_FILTERS, outcome: "rejected" }))
    ).toHaveLength(3);
  });

  it("filters by tag, and by the verifier being wrong", () => {
    const tagged = (tag: typeof NO_FILTERS.tag) =>
      wakeWords.filter((w) => matches(w, { ...NO_FILTERS, tag })).length;
    expect(tagged("all")).toBe(5);
    expect(tagged("untagged")).toBe(2);
    expect(tagged("wake_word")).toBe(2);
    expect(tagged("not_wake_word")).toBe(1);
    expect(tagged("wrong")).toBe(2);
  });

  it("filters by satellite and wake word", () => {
    expect(
      wakeWords.filter((w) =>
        matches(w, { ...NO_FILTERS, satellite: "assist_satellite.hall" })
      )
    ).toHaveLength(1);
    expect(
      wakeWords.filter((w) => matches(w, { ...NO_FILTERS, wakeWord: "hey_jarvis" }))
    ).toHaveLength(1);
    expect(distinct(all, "satellite_id")).toEqual([
      "assist_satellite.hall",
      "assist_satellite.kitchen",
    ]);
  });

  it("keeps the newest first as recordings come and change", () => {
    const older = recording();
    const newer = recording();
    let list = upsert([], older);
    list = upsert(list, newer);
    expect(list.map((r) => r.id)).toEqual([newer.id, older.id]);
    list = upsert(list, { ...older, tag: "wake_word" });
    expect(list.map((r) => [r.id, r.tag])).toEqual([
      [newer.id, null],
      [older.id, "wake_word"],
    ]);
  });
});

describe("one wake word heard by several satellites", () => {
  const heardBy = (answered: string) =>
    ["kitchen", "hall", "office"].map((name, i) => ({
      satellite: `assist_satellite.${name}`,
      clarity_db: 10 - i,
      after_ms: i * 100,
      state: name === answered ? "accepted" : "lost",
      answered: name === answered,
    }));
  const elsewhere = (overrides: Partial<Recording> = {}) =>
    refused({ reason: "answered_elsewhere", verdict: null, ...overrides });

  it("is one wake word, led by the satellite that answered", () => {
    const satellites = heardBy("hall");
    const first = elsewhere({
      utterance: "u1",
      satellite_id: "assist_satellite.kitchen",
      clarity_db: 12,
      satellites,
    });
    const answered = recording({
      utterance: "u1",
      satellite_id: "assist_satellite.hall",
      clarity_db: 9,
      satellites,
    });
    const last = elsewhere({
      utterance: "u1",
      satellite_id: "assist_satellite.office",
      clarity_db: 3,
      satellites,
    });
    const alone = recording();
    const [newest, wakeWord] = group([alone, last, answered, first]);

    expect(newest.lead).toBe(alone);
    expect(newest.others).toEqual([]);
    expect(wakeWord.id).toBe("u1");
    expect(wakeWord.lead).toBe(answered);
    // In the order they arrived
    expect(wakeWord.others).toEqual([first, last]);
    expect(wakeWord.answered).toBe(true);
    expect(members(wakeWord)).toHaveLength(3);
    // Kept apart from the one that answered: not a rejected wake word
    expect(answerOf(first)).toBe("elsewhere");
    expect(reasonText(first, localize)).toBe("hall answered · not checked here");
    expect(
      reasonText(
        elsewhere({
          satellites,
          verdict: {
            accepted: true,
            reason: null,
            confusable: null,
            wake_word_audio_ms: 900,
            detail: {},
          },
        }),
        localize
      )
    ).toBe("hall answered · accepted here too");
  });

  it("is led, when refused, by the clearest satellite the verifier judged", () => {
    const judged = refused({ utterance: "u2", clarity_db: 8 });
    const clearer = refused({
      utterance: "u2",
      clarity_db: 15,
      reason: "refused_elsewhere",
      verdict: null,
    });
    const [wakeWord] = group([clearer, judged]);
    expect(wakeWord.lead).toBe(judged);
    expect(wakeWord.answered).toBe(false);
    expect(answerOf(clearer)).toBe("rejected");
  });

  it("counts as answered when the satellite that answered was not kept", () => {
    const [wakeWord] = group([elsewhere({ utterance: "u3" })]);
    expect(wakeWord.answered).toBe(true);
    expect(matches(wakeWord, { ...NO_FILTERS, outcome: "accepted" })).toBe(true);
  });

  it("is kept by a satellite filter for any satellite that heard it", () => {
    const [wakeWord] = group([
      recording({ utterance: "u4" }),
      elsewhere({ utterance: "u4", satellite_id: "assist_satellite.hall" }),
    ]);
    expect(matches(wakeWord, { ...NO_FILTERS, satellite: "assist_satellite.hall" })).toBe(
      true
    );
    expect(
      matches(wakeWord, { ...NO_FILTERS, satellite: "assist_satellite.office" })
    ).toBe(false);
  });

  it("goes by its lead's tag, and says when the others differ", () => {
    const lead = recording({ utterance: "u5", tag: "wake_word" });
    const [same] = group([lead, elsewhere({ utterance: "u5", tag: "wake_word" })]);
    expect(same.mixed).toBe(false);
    const [mixed] = group([lead, elsewhere({ utterance: "u5", tag: null })]);
    expect(mixed.mixed).toBe(true);
    expect(matches(mixed, { ...NO_FILTERS, tag: "wake_word" })).toBe(true);
    expect(count([mixed]).tagged).toBe(1);
  });
});

describe("waveformMarks", () => {
  it("moves every time from the run's start to the WAV's", () => {
    const { marks, aligned } = waveformMarks(
      recording({
        audio: { start_ms: 500, duration_ms: 2300, sample_rate: 16000, bytes: 0 },
        detection_ms: 1800,
        boundary_ms: 1700,
        verdict: {
          accepted: true,
          reason: null,
          confusable: null,
          wake_word_audio_ms: 1700,
          detail: { offset_ms: 400, wake_start: 0.6, split_ms: 1650, placed_ms: 1700 },
        },
      })
    );
    expect(marks).toEqual([
      { kind: "detection", at: 1.3 },
      { kind: "kaldi", at: 1.15 },
      // Told Home Assistant where Parakeet placed it: one mark, not two
      { kind: "placed", at: 1.2 },
    ]);
    // Kaldi's wake_start is from the start of the window it decoded
    expect(aligned).toEqual({ start: 0.5, end: 1.15 });
  });

  it("has the detection alone when nothing was decoded", () => {
    const { marks, aligned } = waveformMarks(refused({ verdict: null }));
    expect(marks).toEqual([{ kind: "detection", at: 1.8 }]);
    expect(aligned).toBeNull();
  });
});

describe("reasonText", () => {
  const localize = makeLocalize("en");

  it("says why in words", () => {
    expect(reasonText(refused(), localize)).toBe("Last word didn't match");
    expect(
      reasonText(
        refused({
          reason: "confusable",
          verdict: {
            accepted: false,
            reason: "confusable",
            confusable: "okay naruto",
            wake_word_audio_ms: null,
            detail: {},
          },
        }),
        localize
      )
    ).toBe("Sounded more like “okay naruto”");
    expect(reasonText(recording(), localize)).toBeNull();
    expect(reasonText(recording({ outcome: "unanswered" }), localize)).toMatch(/ended/);
  });

  it("says when a wake word was let through unchecked", () => {
    expect(
      reasonText(recording({ reason: "unknown_wake_word", verdict: null }), localize)
    ).toBe("Voice Support can't check this wake word, so it was let through");
  });

  it("shows a reason it has no words for as it is", () => {
    expect(reasonText(refused({ reason: "something_new" }), localize)).toBe(
      "something_new"
    );
  });
});

describe("suggestionKey", () => {
  const settings = (
    own: SettingsState["wake_words"][number]["sensitivity"]
  ): SettingsState => ({
    sensitivity: "balanced",
    sensitivities: ["fewer_false_wakes", "balanced", "fewer_misses"],
    adjustable: true,
    wake_words: [{ id: "okay_nabu", phrase: "okay nabu", sensitivity: own }],
  });

  it("changes with a tag or a sensitivity, not with an untagged recording", () => {
    const tagged = recording({ tag: "wake_word" });
    const untagged = recording();
    const key = suggestionKey([tagged, untagged], settings(null));
    expect(suggestionKey([untagged, tagged], settings(null))).toBe(key);
    expect(suggestionKey([tagged], settings(null))).toBe(key);
    expect(suggestionKey([tagged, recording()], settings(null))).toBe(key);
    expect(suggestionKey([{ ...tagged, tag: "not_wake_word" }], settings(null))).not.toBe(
      key
    );
    expect(suggestionKey([tagged], settings("fewer_misses"))).not.toBe(key);
    expect(
      suggestionKey([tagged], { ...settings(null), sensitivity: "fewer_misses" })
    ).not.toBe(key);
  });
});
