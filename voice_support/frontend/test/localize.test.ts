import { describe, expect, it } from "vitest";

import { activeLocale, makeLocalize } from "../src/common/localize.js";

describe("localize", () => {
  const localize = makeLocalize("en");

  it("finds a key by its path", () => {
    expect(localize("layout.title")).toBe("Voice Support");
  });

  it("fills in placeholders", () => {
    expect(localize("debug.show_more", { count: 50 })).toBe("Show 50 more");
    expect(localize("reason.confusable", { word: "okay naruto" })).toBe(
      "Sounded more like “okay naruto”"
    );
  });

  it("counts with plurals", () => {
    expect(localize("debug.stored", { count: 0, size: "0 byte" })).toBe(
      "No recordings · 0 byte"
    );
    expect(localize("debug.stored", { count: 1, size: "96 kB" })).toBe(
      "1 recording · 96 kB"
    );
    expect(localize("debug.stored", { count: 12, size: "1.2 MB" })).toBe(
      "12 recordings · 1.2 MB"
    );
    expect(localize("debug.delete_all_message", { count: 2 })).toMatch(
      /^2 recordings and their tags are deleted.*can't be undone\.$/
    );
  });

  it("leaves a placeholder it was not given", () => {
    expect(localize("debug.show_more", {})).toBe("Show {count} more");
  });

  it("answers an unknown key with the key", () => {
    expect(localize("no.such.key")).toBe("no.such.key");
  });

  it("has words for every answer and tag", () => {
    for (const key of [
      "outcome.accepted",
      "outcome.rejected",
      "outcome.unanswered",
      "tag.wake_word",
      "tag.not_wake_word",
      "judgment.false_wake",
      "judgment.missed",
      "legend.detection",
      "legend.kaldi",
      "legend.placed",
      "legend.boundary",
    ]) {
      expect(localize(key)).not.toBe(key);
    }
  });
});

describe("activeLocale", () => {
  it("falls back to English", () => {
    expect(activeLocale(["xx-YY"])).toBe("en");
    expect(activeLocale(["en-GB"])).toBe("en");
  });
});
