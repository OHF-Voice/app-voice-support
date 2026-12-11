import { describe, expect, it } from "vitest";

import type { WakeWordView } from "../src/api/types.js";
import {
  addToList,
  cleanEdit,
  editsEqual,
  phraseWords,
  removeFromList,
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
});

describe("edits", () => {
  it("are equal leaving out empty lists", () => {
    expect(editsEqual({}, { confusables: EMPTY, pronunciations: { nabu: EMPTY } })).toBe(
      true
    );
    expect(editsEqual({}, { confusables: { added: ["okay nabby"], removed: [] } })).toBe(
      false
    );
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
    expect(cleanEdit({ confusables: EMPTY }, OKAY_NABU)).toEqual({});
  });

  it("leave out words written as /ipa/", () => {
    expect(phraseWords("Okay /n a b u/ please")).toEqual(["okay", "please"]);
  });
});
