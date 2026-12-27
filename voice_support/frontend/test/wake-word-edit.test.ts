import { describe, expect, it } from "vitest";

import type { WakeWordView } from "../src/api/types.js";
import {
  addToList,
  cleanEdit,
  editsEqual,
  inUse,
  phraseWords,
  removeFromList,
  setPresent,
  spelled,
  toggleInList,
} from "../src/util/wake-word-edit.js";

const EMPTY = { added: [], removed: [] };

const OKAY_NABU: WakeWordView = {
  id: "okay_nabu",
  phrase: "okay nabu",
  edited: false,
  building: false,
  error: null,
  confusables: [{ text: "okay now", shipped: true, removed: false }],
  words: [
    { word: "okay", in_phrase: true, pronunciations: [] },
    { word: "nabu", in_phrase: true, pronunciations: [] },
  ],
  second_opinion: null,
  edit: {},
};

describe("list edits", () => {
  it("match entries as the server does, by case and spacing", () => {
    const list = addToList(EMPTY, "  Okay   Nabby ");
    expect(list.added).toEqual(["Okay Nabby"]);
    expect(addToList(list, "okay nabby")).toBe(list);
    expect(removeFromList(list, "added", "OKAY NABBY").added).toEqual([]);
  });

  it("toggle a shipped entry out and back", () => {
    const out = toggleInList(EMPTY, "removed", "okay now");
    expect(out.removed).toEqual(["okay now"]);
    expect(toggleInList(out, "removed", "Okay Now").removed).toEqual([]);
  });

  it("put an entry in use or out of it, shipped or added", () => {
    const shipped = ["okay namu", "okay naruto"];
    // A shipped one is taken out and put back.
    const out = setPresent(EMPTY, shipped, "Okay Namu", false);
    expect(out).toEqual({ added: [], removed: ["Okay Namu"] });
    expect(setPresent(out, shipped, "okay namu", false)).toBe(out);
    expect(setPresent(out, shipped, "okay namu", true)).toEqual(EMPTY);
    // Any other is added and dropped.
    const added = setPresent(EMPTY, shipped, "okay nobby", true);
    expect(added).toEqual({ added: ["okay nobby"], removed: [] });
    expect(setPresent(added, shipped, "OKAY NOBBY", false)).toEqual(EMPTY);
    expect(inUse(shipped, { added: ["okay nobby"], removed: ["okay namu"] })).toEqual([
      "okay naruto",
      "okay nobby",
    ]);
  });

  it("take spellings Parakeet can write: letters only", () => {
    expect(spelled("  Okay   Nobody's ")).toBe("okay nobody's");
    expect(spelled("okay /n ˈæ b i/")).toBeNull();
    expect(spelled("okay 2")).toBeNull();
    expect(spelled(" ")).toBeNull();
  });
});

describe("edits", () => {
  it("are equal leaving out empty lists", () => {
    expect(editsEqual({}, { confusables: EMPTY, pronunciations: { nabu: EMPTY } })).toBe(
      true
    );
    expect(editsEqual({}, { confusables: { added: ["okay nabby"], removed: [] } })).toBe(
      false
    );
    expect(editsEqual({}, { spellings: EMPTY, rivals: EMPTY })).toBe(true);
    expect(editsEqual({}, { rivals: { added: [], removed: ["okay namu"] } })).toBe(false);
  });

  it("are saved without pronunciations nothing uses", () => {
    const draft = {
      confusables: { added: ["okay nabby /n a b i/"], removed: [] },
      pronunciations: {
        nabu: { added: ["n ˈɑ b u"], removed: [] },
        nabby: { added: ["n ˈæ b i"], removed: [] },
        gone: { added: ["ɡ ɔ n"], removed: [] },
        okay: EMPTY,
      },
    };
    expect(cleanEdit(draft, OKAY_NABU)).toEqual({
      confusables: draft.confusables,
      pronunciations: {
        nabu: draft.pronunciations.nabu,
        nabby: draft.pronunciations.nabby,
      },
    });
    expect(cleanEdit({ confusables: EMPTY, rivals: EMPTY }, OKAY_NABU)).toEqual({});
    const words = { spellings: { added: ["okay nabbu"], removed: [] }, rivals: EMPTY };
    expect(cleanEdit(words, OKAY_NABU)).toEqual({ spellings: words.spellings });
  });

  it("leave out words written as /ipa/", () => {
    expect(phraseWords("Okay /n a b u/ please")).toEqual(["okay", "please"]);
  });
});
