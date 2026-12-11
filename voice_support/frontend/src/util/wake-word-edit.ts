/**
 * A wake word's edit (confusables and pronunciations) as the Settings page
 * changes it before saving. Entries match as the server matches them
 * (``normalize_text`` in ``kaldi/config.py``): case and spacing left out.
 */
import type { ListEdit, WakeWordEdit, WakeWordView } from "../api/types.js";

/** A confusable or pronunciation as edits compare it. */
export function normalized(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(" ").toLowerCase();
}

function has(list: string[], text: string): boolean {
  const key = normalized(text);
  return list.some((entry) => normalized(entry) === key);
}

/** ``text`` added, unless it is already. */
export function addToList(list: ListEdit, text: string): ListEdit {
  const tidy = text.split(/\s+/).filter(Boolean).join(" ");
  if (!tidy || has(list.added, tidy)) return list;
  return { ...list, added: [...list.added, tidy] };
}

/** ``text`` out of one side of the edit. */
export function removeFromList(
  list: ListEdit,
  side: keyof ListEdit,
  text: string
): ListEdit {
  const key = normalized(text);
  return { ...list, [side]: list[side].filter((entry) => normalized(entry) !== key) };
}

/** ``text`` into one side of the edit, or out of it if it is there. */
export function toggleInList(
  list: ListEdit,
  side: keyof ListEdit,
  text: string
): ListEdit {
  if (has(list[side], text)) return removeFromList(list, side, text);
  return { ...list, [side]: [...list[side], text] };
}

function emptyList(list: ListEdit | undefined): boolean {
  return !list || (!list.added.length && !list.removed.length);
}

function listsEqual(a: ListEdit | undefined, b: ListEdit | undefined): boolean {
  if (emptyList(a) || emptyList(b)) return emptyList(a) && emptyList(b);
  const same = (x: string[], y: string[]) =>
    x.length === y.length &&
    x.every((entry, i) => normalized(entry) === normalized(y[i]));
  return same(a!.added, b!.added) && same(a!.removed, b!.removed);
}

/** The same changes, leaving out empty lists. */
export function editsEqual(a: WakeWordEdit, b: WakeWordEdit): boolean {
  if (!listsEqual(a.confusables, b.confusables)) return false;
  const words = new Set([
    ...Object.keys(a.pronunciations ?? {}),
    ...Object.keys(b.pronunciations ?? {}),
  ]);
  return [...words].every((word) =>
    listsEqual(a.pronunciations?.[word], b.pronunciations?.[word])
  );
}

/** The words of a phrase that need a pronunciation: not ones written in
 * ``/ipa/`` (``tokenize_phrase``). */
export function phraseWords(phrase: string): string[] {
  return [...phrase.matchAll(/\/[^/]+\/|\S+/g)]
    .map((match) => match[0])
    .filter((token) => !token.startsWith("/"))
    .map((token) => token.toLowerCase());
}

/** ``draft`` as it is saved: no empty lists, and no pronunciations for a
 * word neither the wake phrase nor an added confusable uses any more. */
export function cleanEdit(draft: WakeWordEdit, wake: WakeWordView): WakeWordEdit {
  const edit: WakeWordEdit = {};
  if (!emptyList(draft.confusables)) edit.confusables = draft.confusables;
  const used = new Set([
    ...wake.words.filter((w) => w.in_phrase).map((w) => w.word),
    ...(draft.confusables?.added ?? []).flatMap(phraseWords),
  ]);
  const pronunciations = Object.fromEntries(
    Object.entries(draft.pronunciations ?? {}).filter(
      ([word, list]) => used.has(word) && !emptyList(list)
    )
  );
  if (Object.keys(pronunciations).length) edit.pronunciations = pronunciations;
  return edit;
}
