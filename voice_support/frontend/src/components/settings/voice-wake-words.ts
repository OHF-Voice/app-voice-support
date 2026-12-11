/**
 * The wake words on the Settings page: each one's confusables (phrases it
 * must not be taken for), the pronunciations of its words, and the words of
 * Parakeet's second opinion on it (how it spells the wake word, and its
 * rivals), as shipped and as changed here (``wake_editor.py``).
 *
 * Changes are a draft until saved: saving rebuilds the wake word's graphs
 * on the server, about 2 s on a desktop PC (not yet timed on a Home
 * Assistant Green), and the old ones go on verifying until the new ones
 * are in. A change to Parakeet's words alone rebuilds only its graphs,
 * about 10 ms.
 */
import { consume } from "@lit/context";
import { mdiClose, mdiPlus, mdiRestore } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import { customElement, query, state } from "lit/decorators.js";

import "@home-assistant/webawesome/dist/components/button/button.js";
import "@home-assistant/webawesome/dist/components/icon/icon.js";
import "@home-assistant/webawesome/dist/components/option/option.js";
import "@home-assistant/webawesome/dist/components/select/select.js";
import "@home-assistant/webawesome/dist/components/spinner/spinner.js";

import { apiErrorDetails } from "../../api/api-error.js";
import type {
  ListEdit,
  WakeWordEdit,
  WakeWordView,
  WakeWordsState,
} from "../../api/types.js";
import type { VoiceApi } from "../../api/voice-api.js";
import type { LocalizeFunc } from "../../common/localize.js";
import { apiContext, localizeContext, wakeWordsContext } from "../../context/index.js";
import { voiceStyles } from "../../styles/shared.js";
import {
  addToList,
  cleanEdit,
  editsEqual,
  inUse,
  normalized,
  removeFromList,
  setPresent,
  spelled,
  toggleInList,
} from "../../util/wake-word-edit.js";
import { notifyError, notifySuccess } from "../../util/notify.js";
import { registerMdiIcons } from "../../util/register-icons.js";
import type { VoiceConfirmDialog } from "../confirm-dialog.js";
import "../confirm-dialog.js";

registerMdiIcons({ close: mdiClose, plus: mdiPlus, restore: mdiRestore });

/** A confusable waiting for the pronunciations of words the model lacks. */
interface PendingConfusable {
  text: string;
  /** Word -> phonemes typed so far. */
  missing: Record<string, string>;
}

@customElement("voice-wake-words")
export class VoiceWakeWords extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @consume({ context: apiContext })
  private _api?: VoiceApi;

  @consume({ context: wakeWordsContext, subscribe: true })
  @state()
  private _state: WakeWordsState | null = null;

  @state() private _selected: string | null = null;
  /** The selected wake word's edit as changed here, not yet saved. */
  @state() private _draft: WakeWordEdit = {};
  /** What the draft started from: the server's edit when it was taken. */
  private _draftBase: WakeWordEdit = {};
  @state() private _saving = false;
  @state() private _confusableText = "";
  @state() private _pending: PendingConfusable | null = null;
  /** Word -> phonemes being typed in its "add a pronunciation" field. */
  @state() private _newPronunciation: Record<string, string> = {};
  @state() private _spellingText = "";
  @state() private _rivalText = "";

  @query("voice-confirm-dialog") private _confirm?: VoiceConfirmDialog;

  static styles = [
    voiceStyles,
    css`
      :host {
        display: block;
      }
      .card {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-m);
        padding: var(--wa-space-l);
        background: var(--wa-color-surface-raised);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-l);
      }
      h2 {
        margin: 0;
        font-size: var(--wa-font-size-l);
        font-weight: var(--wa-font-weight-semibold);
      }
      /* A bar in the brand colour sets each list apart. */
      h3 {
        margin: var(--wa-space-xs) 0 0;
        padding-inline-start: var(--wa-space-xs);
        border-inline-start: 3px solid var(--voice-primary);
        font-size: var(--wa-font-size-m);
        font-weight: var(--wa-font-weight-semibold);
      }
      p {
        margin: 0;
        line-height: var(--wa-line-height-normal);
      }
      .hint {
        color: var(--wa-color-text-quiet);
        font-size: var(--wa-font-size-s);
        line-height: var(--wa-line-height-normal);
      }
      .warning {
        color: var(--voice-warning, var(--wa-color-warning-on-quiet));
      }
      section {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-s);
      }
      .chips {
        display: flex;
        flex-wrap: wrap;
        gap: var(--wa-space-2xs);
      }
      .chip {
        display: inline-flex;
        align-items: center;
        gap: var(--wa-space-3xs);
        padding: var(--wa-space-3xs) var(--wa-space-2xs) var(--wa-space-3xs)
          var(--wa-space-xs);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-pill);
        font-size: var(--wa-font-size-s);
        background: var(--wa-color-surface-default);
      }
      /* Added here: green, as an accepted wake word is on the Debug page. */
      .chip.added {
        border-color: var(--voice-success);
        background: color-mix(in srgb, var(--voice-success), transparent 85%);
      }
      /* Taken out here: red, and struck through. */
      .chip.removed {
        border-color: color-mix(in srgb, var(--voice-error), transparent 40%);
        background: color-mix(in srgb, var(--voice-error), transparent 88%);
      }
      .chip.removed span {
        text-decoration: line-through;
        color: var(--wa-color-text-quiet);
      }
      /* The spelling the second opinion scores: the brand colour. */
      .chip.scored {
        border-color: var(--voice-primary);
        background: var(--voice-tint-strong);
        padding-inline-end: var(--wa-space-3xs);
      }
      .legend {
        display: flex;
        flex-wrap: wrap;
        gap: var(--wa-space-xs);
        align-items: center;
        font-size: var(--wa-font-size-s);
      }
      .unsaved {
        color: var(--voice-warning);
        font-size: var(--wa-font-size-s);
      }
      .chip button {
        display: inline-flex;
        padding: 0;
        border: none;
        background: none;
        color: var(--wa-color-text-quiet);
        cursor: pointer;
        border-radius: var(--wa-border-radius-circle);
      }
      .chip button:hover,
      .chip button:focus-visible {
        color: var(--wa-color-text-normal);
        outline: var(--voice-focus-outline);
      }
      .phonemes {
        font-family: var(--wa-font-family-code);
      }
      .word {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-2xs);
      }
      .word-name {
        font-weight: var(--wa-font-weight-semibold);
      }
      .add {
        display: flex;
        gap: var(--wa-space-xs);
        align-items: center;
        flex-wrap: wrap;
      }
      input {
        flex: 1;
        min-width: 12em;
        padding: var(--wa-space-2xs) var(--wa-space-xs);
        font: inherit;
        color: var(--wa-color-text-normal);
        background: var(--wa-color-surface-default);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-m);
      }
      input:focus-visible {
        outline: none;
        box-shadow: var(--voice-focus-ring);
        border-color: var(--voice-primary);
      }
      input.phonemes-input {
        font-family: var(--wa-font-family-code);
      }
      .pending {
        display: flex;
        flex-direction: column;
        gap: var(--wa-space-xs);
        padding: var(--wa-space-s);
        border: var(--wa-border-width-s) dashed var(--wa-color-surface-border);
        border-radius: var(--wa-border-radius-m);
      }
      details summary {
        cursor: pointer;
        color: var(--wa-color-text-quiet);
        font-size: var(--wa-font-size-s);
      }
      details .hint {
        margin: var(--wa-space-xs) 0;
      }
      .sounds {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(13em, 1fr));
        gap: var(--wa-space-3xs) var(--wa-space-m);
        margin: 0;
        padding: 0;
        list-style: none;
        font-size: var(--wa-font-size-s);
      }
      .sounds li {
        display: grid;
        grid-template-columns: 2.5em 5em 1fr;
        align-items: baseline;
        gap: var(--wa-space-2xs);
      }
      .sound {
        font-family: var(--wa-font-family-code);
        font-weight: var(--wa-font-weight-semibold);
      }
      .mark {
        font-family: var(--wa-font-family-code);
        font-size: var(--wa-font-size-xl);
        font-weight: var(--wa-font-weight-bold);
        line-height: 0;
        color: var(--wa-color-text-normal);
      }
      .said {
        font-family: var(--wa-font-family-code);
        color: var(--wa-color-text-quiet);
      }
      .said strong {
        color: var(--wa-color-text-normal);
      }
      .actions {
        display: flex;
        gap: var(--wa-space-xs);
        align-items: center;
        flex-wrap: wrap;
      }
      .actions .spacer {
        flex: 1;
      }
      .building {
        display: inline-flex;
        gap: var(--wa-space-xs);
        align-items: center;
        color: var(--wa-color-text-quiet);
      }
      h4 {
        margin: 0;
        font-size: var(--wa-font-size-s);
        font-weight: var(--wa-font-weight-semibold);
      }
      /* Set apart from the spelling: a space before it is dropped in the
         chip's flex row. */
      .tag {
        margin-inline-start: var(--wa-space-xs);
        padding: 0 var(--wa-space-xs);
        border-radius: var(--wa-border-radius-pill);
        background: var(--voice-primary);
        color: var(--voice-on-primary);
        font-size: var(--wa-font-size-2xs);
        font-weight: var(--wa-font-weight-semibold);
        line-height: 1.7;
      }
    `,
  ];

  // -- State -------------------------------------------------------------

  private get _wakeWord(): WakeWordView | null {
    const words = this._state?.wake_words ?? [];
    return words.find((w) => w.id === this._selected) ?? words[0] ?? null;
  }

  private get _dirty(): boolean {
    return !editsEqual(this._draft, this._draftBase);
  }

  protected willUpdate(): void {
    const wake = this._wakeWord;
    if (!wake) return;
    if (this._selected !== wake.id) {
      this._select(wake);
      return;
    }
    // The server's edit changed under an untouched draft: follow it.
    if (!this._dirty && !editsEqual(wake.edit, this._draftBase)) {
      this._draft = structuredClone(wake.edit);
      this._draftBase = structuredClone(wake.edit);
    }
  }

  private _select(wake: WakeWordView): void {
    this._selected = wake.id;
    this._draft = structuredClone(wake.edit);
    this._draftBase = structuredClone(wake.edit);
    this._pending = null;
    this._confusableText = "";
    this._newPronunciation = {};
    this._spellingText = "";
    this._rivalText = "";
  }

  private _setConfusables(change: (list: ListEdit) => ListEdit): void {
    const confusables = this._draft.confusables ?? { added: [], removed: [] };
    this._draft = { ...this._draft, confusables: change(confusables) };
  }

  private _setList(
    key: "spellings" | "rivals",
    change: (list: ListEdit) => ListEdit
  ): void {
    const list = this._draft[key] ?? { added: [], removed: [] };
    this._draft = { ...this._draft, [key]: change(list) };
  }

  private _setPronunciations(word: string, change: (list: ListEdit) => ListEdit): void {
    const all = { ...(this._draft.pronunciations ?? {}) };
    all[word] = change(all[word] ?? { added: [], removed: [] });
    this._draft = { ...this._draft, pronunciations: all };
  }

  // -- Confusables ---------------------------------------------------------

  private async _addConfusable(): Promise<void> {
    const wake = this._wakeWord;
    const text = this._confusableText.trim().split(/\s+/).join(" ");
    if (!wake || !text || !this._api) return;
    try {
      const words = await this._api.lookUpPhrase(wake.id, text);
      // A word an earlier added confusable already gave a pronunciation.
      const given = this._draft.pronunciations ?? {};
      const missing: Record<string, string> = {};
      for (const { word, pronunciations } of words) {
        if (!pronunciations.length && !given[word]?.added.length) missing[word] = "";
      }
      this._confusableText = "";
      if (Object.keys(missing).length) {
        this._pending = { text, missing };
        return;
      }
      this._putConfusable(text);
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
    }
  }

  private async _finishPending(): Promise<void> {
    const pending = this._pending;
    const wake = this._wakeWord;
    if (!pending || !wake || !this._api) return;
    const checked: Record<string, string> = {};
    for (const [word, phonemes] of Object.entries(pending.missing)) {
      try {
        checked[word] = await this._api.checkPhonemes(wake.id, phonemes);
      } catch (err) {
        notifyError(
          this._localize("wake_words.bad_phonemes", {
            word,
            details: apiErrorDetails(err),
          })
        );
        return;
      }
    }
    for (const [word, phonemes] of Object.entries(checked)) {
      this._setPronunciations(word, (list) => addToList(list, phonemes));
    }
    this._putConfusable(pending.text);
    this._pending = null;
  }

  private _putConfusable(text: string): void {
    const wake = this._wakeWord;
    if (!wake) return;
    const shipped = wake.confusables.find(
      (c) => c.shipped && normalized(c.text) === normalized(text)
    );
    if (shipped) {
      // Taken out earlier: putting it back is the same as restoring it.
      this._setConfusables((list) => removeFromList(list, "removed", text));
      this._restoreRival(text);
      return;
    }
    this._setConfusables((list) => addToList(list, text));
    this._followConfusable(text, true);
  }

  private _toggleShippedConfusable(text: string): void {
    const restoring = (this._draft.confusables?.removed ?? []).some(
      (t) => normalized(t) === normalized(text)
    );
    this._setConfusables((list) => toggleInList(list, "removed", text));
    if (restoring) this._restoreRival(text);
    else this._followConfusable(text, false);
  }

  private _dropAddedConfusable(text: string): void {
    this._setConfusables((list) => removeFromList(list, "added", text));
    this._followConfusable(text, false);
  }

  // -- The second opinion's words ---------------------------------------------

  private _shipped(key: "spellings" | "rivals"): string[] {
    const opinion = this._wakeWord?.second_opinion;
    return (opinion?.[key] ?? []).filter((entry) => entry.shipped).map((e) => e.text);
  }

  private _inUse(key: "spellings" | "rivals"): string[] {
    return inUse(this._shipped(key), this._draft[key]);
  }

  /** A confusable added or taken out does the same to Parakeet's rivals:
   * otherwise its second opinion could overturn a rejection by a
   * confusable someone added, and keep one by a confusable they took out.
   * One written in phonemes has no spelling to be a rival. */
  private _followConfusable(text: string, present: boolean): void {
    const rival = spelled(text);
    if (!this._wakeWord?.second_opinion || !rival) return;
    if (present && this._inUse("spellings").some((s) => normalized(s) === rival)) return;
    this._setList("rivals", (list) =>
      setPresent(list, this._shipped("rivals"), rival, present)
    );
  }

  /** A shipped confusable put back puts back its rival, if it had one: not
   * every confusable is a rival (``ctc_wake.WAKE_WORDS``). */
  private _restoreRival(text: string): void {
    const rival = spelled(text);
    const shipped = this._shipped("rivals");
    if (!rival || !shipped.some((r) => normalized(r) === rival)) return;
    this._setList("rivals", (list) => setPresent(list, shipped, rival, true));
  }

  private _addSpelling(): void {
    const text = spelled(this._spellingText);
    if (!text) {
      notifyError(
        this._localize("wake_words.not_spelled", { text: this._spellingText.trim() })
      );
      return;
    }
    if (this._inUse("rivals").some((r) => normalized(r) === text)) {
      notifyError(this._localize("wake_words.spelling_is_rival", { text }));
      return;
    }
    this._setList("spellings", (list) =>
      setPresent(list, this._shipped("spellings"), text, true)
    );
    this._spellingText = "";
  }

  /** The spelling the second opinion scores: the first shipped, which
   * stays (``edited_spellings`` in ``ctc_wake.py``). */
  private get _scored(): string | undefined {
    return this._shipped("spellings")[0];
  }

  private _removeSpelling(text: string): void {
    const scored = this._scored;
    if (scored && normalized(text) === normalized(scored)) return;
    this._setList("spellings", (list) =>
      setPresent(list, this._shipped("spellings"), text, false)
    );
  }

  private _addRival(): void {
    const text = spelled(this._rivalText);
    if (!text) {
      notifyError(
        this._localize("wake_words.not_spelled", { text: this._rivalText.trim() })
      );
      return;
    }
    if (this._inUse("spellings").some((s) => normalized(s) === text)) {
      notifyError(this._localize("wake_words.rival_is_spelling", { text }));
      return;
    }
    this._setList("rivals", (list) =>
      setPresent(list, this._shipped("rivals"), text, true)
    );
    this._rivalText = "";
  }

  // -- Pronunciations -------------------------------------------------------

  private async _addPronunciation(word: string): Promise<void> {
    const wake = this._wakeWord;
    const phonemes = (this._newPronunciation[word] ?? "").trim();
    if (!wake || !phonemes || !this._api) return;
    try {
      const checked = await this._api.checkPhonemes(wake.id, phonemes);
      this._setPronunciations(word, (list) => {
        // Taken out earlier: restoring it rather than adding a copy.
        if (list.removed.some((p) => normalized(p) === normalized(checked))) {
          return removeFromList(list, "removed", checked);
        }
        return addToList(list, checked);
      });
      this._newPronunciation = { ...this._newPronunciation, [word]: "" };
    } catch (err) {
      notifyError(
        this._localize("wake_words.bad_phonemes", { word, details: apiErrorDetails(err) })
      );
    }
  }

  // -- Saving --------------------------------------------------------------

  private async _save(): Promise<void> {
    const wake = this._wakeWord;
    if (!wake || !this._api) return;
    this._saving = true;
    try {
      await this._api.editWakeWord(wake.id, cleanEdit(this._draft, wake));
      notifySuccess(this._localize("wake_words.saved", { name: wake.phrase }));
      const saved = this._state?.wake_words.find((w) => w.id === wake.id);
      if (saved) this._select(saved);
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
    } finally {
      this._saving = false;
    }
  }

  private _discard(): void {
    const wake = this._wakeWord;
    if (wake) this._select(wake);
  }

  private async _reset(): Promise<void> {
    const wake = this._wakeWord;
    if (!wake || !this._api) return;
    this._saving = true;
    try {
      await this._api.resetWakeWord(wake.id);
      notifySuccess(this._localize("wake_words.reset_done", { name: wake.phrase }));
      const saved = this._state?.wake_words.find((w) => w.id === wake.id);
      if (saved) this._select(saved);
    } catch (err) {
      notifyError(this._localize("errors.generic", { details: apiErrorDetails(err) }));
    } finally {
      this._saving = false;
    }
  }

  // -- Rendering -----------------------------------------------------------

  protected render() {
    const state = this._state;
    if (!state || !state.wake_words.length) return nothing;
    const l = this._localize;
    const wake = this._wakeWord;
    return html`<section class="card">
      <h2>${l("wake_words.heading")}</h2>
      <p>${l("wake_words.intro")}</p>
      ${
        state.editable
          ? html`<div class="legend">
              <span class="chip added"><span>${l("wake_words.legend_added")}</span></span>
              <span class="chip removed"
                ><span>${l("wake_words.legend_removed")}</span></span
              >
            </div>`
          : html`<p class="hint">${l("wake_words.not_editable")}</p>`
      }
      ${
        state.wake_words.length > 1
          ? html`<wa-select
              label=${l("wake_words.choose")}
              .value=${wake?.id ?? ""}
              ?disabled=${this._dirty || this._saving || this._pending !== null}
              @change=${(event: Event) => {
                const id = (event.target as HTMLSelectElement).value;
                const next = state.wake_words.find((w) => w.id === id);
                if (next) this._select(next);
              }}
            >
              ${state.wake_words.map(
                (w) =>
                  html`<wa-option value=${w.id}
                    >${w.phrase}${w.edited ? ` · ${l("wake_words.edited")}` : ""}</wa-option
                  >`
              )}
            </wa-select>`
          : nothing
      }
      ${wake ? this._renderWakeWord(wake, state) : nothing}
      <voice-confirm-dialog
        destructive
        .heading=${l("wake_words.reset_heading", { name: wake?.phrase ?? "" })}
        .message=${l("wake_words.reset_message")}
        .confirmLabel=${l("wake_words.reset")}
        @confirm=${() => void this._reset()}
      ></voice-confirm-dialog>
    </section>`;
  }

  private _renderWakeWord(wake: WakeWordView, state: WakeWordsState) {
    const l = this._localize;
    const busy = this._saving || wake.building || !state.editable;
    return html`
      ${
        wake.error
          ? html`<p class="warning">
              ${l("wake_words.not_applied", { details: wake.error })}
            </p>`
          : nothing
      }
      ${this._renderPronunciations(wake, state, busy)}
      ${this._renderConfusables(wake, busy)} ${this._renderSecondOpinion(wake, busy)}
      <div class="actions">
        ${
          wake.building || this._saving
            ? html`<span class="building"
                ><wa-spinner></wa-spinner>${l("wake_words.building")}</span
              >`
            : nothing
        }
        <span class="spacer"></span>
        ${
          this._dirty && !this._saving
            ? html`<span class="unsaved">${l("wake_words.unsaved")}</span>`
            : nothing
        }
        ${
          wake.edited
            ? html`<wa-button
                appearance="plain"
                size="small"
                ?disabled=${busy}
                @click=${() => this._confirm?.open()}
                ><wa-icon slot="start" library="mdi" name="restore"></wa-icon>${l(
                  "wake_words.reset"
                )}</wa-button
              >`
            : nothing
        }
        <wa-button
          appearance="outlined"
          size="small"
          ?disabled=${busy || (!this._dirty && !this._pending)}
          @click=${() => this._discard()}
          >${l("wake_words.discard")}</wa-button
        >
        <wa-button
          variant="brand"
          size="small"
          ?disabled=${busy || !this._dirty || this._pending !== null}
          @click=${() => void this._save()}
          >${l("wake_words.save")}</wa-button
        >
      </div>
    `;
  }

  private _renderPronunciations(
    wake: WakeWordView,
    state: WakeWordsState,
    busy: boolean
  ) {
    const l = this._localize;
    const edits = this._draft.pronunciations ?? {};
    // Words a confusable added here needs, besides the server's.
    const words = [
      ...wake.words,
      ...Object.keys(edits)
        .filter((w) => !wake.words.some((v) => v.word === w))
        .map((word) => ({ word, in_phrase: false, pronunciations: [] })),
    ];
    return html`<section>
      <h3>${l("wake_words.pronunciations")}</h3>
      <p class="hint">${l("wake_words.pronunciations_intro")}</p>
      ${words.map((word) => {
        const edit = edits[word.word] ?? { added: [], removed: [] };
        const removed = new Set(edit.removed.map(normalized));
        const shipped = word.pronunciations.filter((p) => p.shipped);
        const known = new Set(shipped.map((p) => normalized(p.phonemes)));
        const added = edit.added.filter((p) => !known.has(normalized(p)));
        return html`<div class="word">
          <span class="word-name"
            >${word.word}${
              word.in_phrase
                ? nothing
                : html` <span class="hint">${l("wake_words.for_confusable")}</span>`
            }</span
          >
          <div class="chips">
            ${shipped.map((p) => {
              const gone = removed.has(normalized(p.phonemes));
              return html`<span class="chip ${gone ? "removed" : ""}"
                ><span class="phonemes">${p.phonemes}</span
                ><button
                  ?disabled=${busy}
                  title=${gone ? l("wake_words.restore") : l("wake_words.remove")}
                  aria-label=${gone ? l("wake_words.restore") : l("wake_words.remove")}
                  @click=${() =>
                    this._setPronunciations(word.word, (list) =>
                      toggleInList(list, "removed", p.phonemes)
                    )}
                >
                  <wa-icon
                    library="mdi"
                    name=${gone ? "restore" : "close"}
                  ></wa-icon></button
              ></span>`;
            })}
            ${added.map(
              (p) =>
                html`<span class="chip added"
                  ><span class="phonemes">${p}</span
                  ><button
                    ?disabled=${busy}
                    title=${l("wake_words.remove")}
                    aria-label=${l("wake_words.remove")}
                    @click=${() =>
                      this._setPronunciations(word.word, (list) =>
                        removeFromList(list, "added", p)
                      )}
                  >
                    <wa-icon library="mdi" name="close"></wa-icon></button
                ></span>`
            )}
          </div>
          <div class="add">
            <input
              class="phonemes-input"
              .value=${this._newPronunciation[word.word] ?? ""}
              placeholder=${l("wake_words.phonemes_placeholder")}
              aria-label=${l("wake_words.add_pronunciation_of", { word: word.word })}
              ?disabled=${busy}
              @input=${(event: Event) => {
                this._newPronunciation = {
                  ...this._newPronunciation,
                  [word.word]: (event.target as HTMLInputElement).value,
                };
              }}
              @keydown=${(event: KeyboardEvent) => {
                if (event.key === "Enter") void this._addPronunciation(word.word);
              }}
            />
            <wa-button
              appearance="outlined"
              size="small"
              ?disabled=${busy || !(this._newPronunciation[word.word] ?? "").trim()}
              @click=${() => void this._addPronunciation(word.word)}
              ><wa-icon slot="start" library="mdi" name="plus"></wa-icon>${l(
                "wake_words.add"
              )}</wa-button
            >
          </div>
        </div>`;
      })}
      ${this._renderPhonemeList(state)}
    </section>`;
  }

  private _renderPhonemeList(state: WakeWordsState) {
    if (!state.phonemes.length) return nothing;
    const l = this._localize;
    return html`<details>
      <summary>${l("wake_words.phoneme_list")}</summary>
      <p class="hint">${l("wake_words.sounds_hint")}</p>
      <p class="hint">
        <span class="mark">ˈ</span> ${l("wake_words.stress_primary")}
        <span class="mark">ˌ</span> ${l("wake_words.stress_secondary")}
      </p>
      <ul class="sounds">
        ${state.phonemes.map((p) => {
          const symbols = new Set(p.symbols);
          return html`<li>
            <span class="sound">${p.symbols[0]}</span>
            <span>${p.example ?? ""}</span>
            <span class="said"
              >${(p.pronunciation ?? "").split(" ").map((phoneme, i) => {
                const space = i ? " " : "";
                return symbols.has(phoneme)
                  ? html`${space}<strong>${phoneme}</strong>`
                  : `${space}${phoneme}`;
              })}</span
            >
          </li>`;
        })}
      </ul>
    </details>`;
  }

  private _renderConfusables(wake: WakeWordView, busy: boolean) {
    const l = this._localize;
    const edit = this._draft.confusables ?? { added: [], removed: [] };
    const removed = new Set(edit.removed.map(normalized));
    const shipped = wake.confusables.filter((c) => c.shipped);
    const known = new Set(shipped.map((c) => normalized(c.text)));
    const added = edit.added.filter((t) => !known.has(normalized(t)));
    const pending = this._pending;
    return html`<section>
      <h3>${l("wake_words.confusables")}</h3>
      <p class="hint">${l("wake_words.confusables_intro")}</p>
      <div class="chips">
        ${added.map(
          (text) =>
            html`<span class="chip added"
              ><span>${text}</span
              ><button
                ?disabled=${busy}
                title=${l("wake_words.remove")}
                aria-label=${l("wake_words.remove")}
                @click=${() => this._dropAddedConfusable(text)}
              >
                <wa-icon library="mdi" name="close"></wa-icon></button
            ></span>`
        )}
        ${shipped.map((c) => {
          const gone = removed.has(normalized(c.text));
          return html`<span class="chip ${gone ? "removed" : ""}"
            ><span>${c.text}</span
            ><button
              ?disabled=${busy}
              title=${gone ? l("wake_words.restore") : l("wake_words.remove")}
              aria-label=${gone ? l("wake_words.restore") : l("wake_words.remove")}
              @click=${() => this._toggleShippedConfusable(c.text)}
            >
              <wa-icon library="mdi" name=${gone ? "restore" : "close"}></wa-icon></button
          ></span>`;
        })}
      </div>
      ${
        pending
          ? html`<div class="pending">
              <p>${l("wake_words.needs_pronunciation", { phrase: pending.text })}</p>
              ${Object.entries(pending.missing).map(
                ([word, phonemes]) =>
                  html`<div class="add">
                    <span class="word-name">${word}</span>
                    <input
                      class="phonemes-input"
                      .value=${phonemes}
                      placeholder=${l("wake_words.phonemes_placeholder")}
                      aria-label=${l("wake_words.add_pronunciation_of", { word })}
                      @input=${(event: Event) => {
                        this._pending = {
                          ...pending,
                          missing: {
                            ...pending.missing,
                            [word]: (event.target as HTMLInputElement).value,
                          },
                        };
                      }}
                    />
                  </div>`
              )}
              <div class="actions">
                <span class="spacer"></span>
                <wa-button
                  appearance="outlined"
                  size="small"
                  @click=${() => (this._pending = null)}
                  >${l("layout.cancel")}</wa-button
                >
                <wa-button
                  variant="brand"
                  size="small"
                  ?disabled=${Object.values(pending.missing).some((p) => !p.trim())}
                  @click=${() => void this._finishPending()}
                  >${l("wake_words.add")}</wa-button
                >
              </div>
            </div>`
          : html`<div class="add">
              <input
                .value=${this._confusableText}
                placeholder=${l("wake_words.confusable_placeholder", { phrase: wake.phrase })}
                aria-label=${l("wake_words.add_confusable")}
                ?disabled=${busy}
                @input=${(event: Event) => {
                  this._confusableText = (event.target as HTMLInputElement).value;
                }}
                @keydown=${(event: KeyboardEvent) => {
                  if (event.key === "Enter") void this._addConfusable();
                }}
              />
              <wa-button
                appearance="outlined"
                size="small"
                ?disabled=${busy || !this._confusableText.trim()}
                @click=${() => void this._addConfusable()}
                ><wa-icon slot="start" library="mdi" name="plus"></wa-icon>${l(
                  "wake_words.add"
                )}</wa-button
              >
            </div>`
      }
    </section>`;
  }

  private _renderSecondOpinion(wake: WakeWordView, busy: boolean) {
    const opinion = wake.second_opinion;
    if (!opinion) return nothing;
    const l = this._localize;
    const spellings = this._draft.spellings ?? { added: [], removed: [] };
    const rivals = this._draft.rivals ?? { added: [], removed: [] };
    const scored = this._scored;
    const isScored = (text: string) =>
      !!scored && normalized(text) === normalized(scored);
    const tags = (text: string) =>
      isScored(text)
        ? html`<span class="tag" title=${l("wake_words.scored_hint")}
            >${l("wake_words.scored")}</span
          >`
        : nothing;
    return html`<section>
      <h3>${l("wake_words.second_opinion")}</h3>
      <p class="hint">${l("wake_words.second_opinion_intro")}</p>
      <h4>${l("wake_words.spellings")}</h4>
      <p class="hint">${l("wake_words.spellings_intro")}</p>
      ${this._renderChips(this._shipped("spellings"), spellings, busy, {
        toggle: (text, gone) =>
          gone
            ? this._setList("spellings", (list) =>
                setPresent(list, this._shipped("spellings"), text, true)
              )
            : this._removeSpelling(text),
        drop: (text) => this._removeSpelling(text),
        tags,
        locked: isScored,
        addedFirst: false,
      })}
      ${this._renderAdd(
        this._spellingText,
        (text) => (this._spellingText = text),
        () => this._addSpelling(),
        l("wake_words.spelling_placeholder", { phrase: wake.phrase }),
        l("wake_words.add_spelling"),
        busy
      )}
      <h4>${l("wake_words.rivals")}</h4>
      <p class="hint">${l("wake_words.rivals_intro")}</p>
      ${this._renderChips(this._shipped("rivals"), rivals, busy, {
        toggle: (text) =>
          this._setList("rivals", (list) => toggleInList(list, "removed", text)),
        drop: (text) =>
          this._setList("rivals", (list) => removeFromList(list, "added", text)),
        addedFirst: true,
      })}
      ${this._renderAdd(
        this._rivalText,
        (text) => (this._rivalText = text),
        () => this._addRival(),
        l("wake_words.rival_placeholder", { phrase: wake.phrase }),
        l("wake_words.add_rival"),
        busy
      )}
    </section>`;
  }

  /** A list as shipped, with each entry taken out or put back, and the
   * entries added here, which can be dropped. */
  private _renderChips(
    shipped: string[],
    edit: ListEdit,
    busy: boolean,
    actions: {
      toggle: (text: string, gone: boolean) => void;
      drop: (text: string) => void;
      tags?: (text: string) => unknown;
      /** An entry that cannot be taken out. */
      locked?: (text: string) => boolean;
      addedFirst: boolean;
    }
  ) {
    const l = this._localize;
    const removed = new Set(edit.removed.map(normalized));
    const known = new Set(shipped.map(normalized));
    const added = edit.added.filter((t) => !known.has(normalized(t)));
    const shippedChips = shipped.map((text) => {
      if (actions.locked?.(text)) {
        return html`<span class="chip scored"
          ><span>${text}</span>${actions.tags?.(text)}</span
        >`;
      }
      const gone = removed.has(normalized(text));
      return html`<span class="chip ${gone ? "removed" : ""}"
        ><span>${text}</span>${gone ? nothing : actions.tags?.(text)}<button
          ?disabled=${busy}
          title=${gone ? l("wake_words.restore") : l("wake_words.remove")}
          aria-label=${gone ? l("wake_words.restore") : l("wake_words.remove")}
          @click=${() => actions.toggle(text, gone)}
        >
          <wa-icon library="mdi" name=${gone ? "restore" : "close"}></wa-icon></button
      ></span>`;
    });
    const addedChips = added.map(
      (text) =>
        html`<span class="chip added"
          ><span>${text}</span>${actions.tags?.(text)}<button
            ?disabled=${busy}
            title=${l("wake_words.remove")}
            aria-label=${l("wake_words.remove")}
            @click=${() => actions.drop(text)}
          >
            <wa-icon library="mdi" name="close"></wa-icon></button
        ></span>`
    );
    return html`<div class="chips">
      ${actions.addedFirst ? [...addedChips, ...shippedChips] : [...shippedChips, ...addedChips]}
    </div>`;
  }

  private _renderAdd(
    value: string,
    onInput: (text: string) => void,
    onAdd: () => void,
    placeholder: string,
    label: string,
    busy: boolean
  ) {
    return html`<div class="add">
      <input
        .value=${value}
        placeholder=${placeholder}
        aria-label=${label}
        ?disabled=${busy}
        @input=${(event: Event) => onInput((event.target as HTMLInputElement).value)}
        @keydown=${(event: KeyboardEvent) => {
          if (event.key === "Enter" && value.trim()) onAdd();
        }}
      />
      <wa-button
        appearance="outlined"
        size="small"
        ?disabled=${busy || !value.trim()}
        @click=${onAdd}
        ><wa-icon slot="start" library="mdi" name="plus"></wa-icon>${this._localize(
          "wake_words.add"
        )}</wa-button
      >
    </div>`;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-wake-words": VoiceWakeWords;
  }
}
