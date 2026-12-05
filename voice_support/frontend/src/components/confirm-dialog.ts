// From the ESPHome Device Builder frontend (esphome/device-builder-frontend, Apache-2.0).
import { consume } from "@lit/context";
import { mdiAlertOutline } from "@mdi/js";
import { css, html, LitElement, nothing } from "lit";
import { customElement, property, state } from "lit/decorators.js";
import type { LocalizeFunc } from "../common/localize.js";
import { localizeContext } from "../context/index.js";
import { modalDialogStyles } from "../styles/modal-dialog.js";
import { voiceStyles } from "../styles/shared.js";
import { DialogOpenController } from "../util/dialog-open-controller.js";
import { registerMdiIcons } from "../util/register-icons.js";

import "@home-assistant/webawesome/dist/components/icon/icon.js";
import "./base-dialog.js";

registerMdiIcons({ "alert-outline": mdiAlertOutline });

@customElement("voice-confirm-dialog")
export class VoiceConfirmDialog extends LitElement {
  @consume({ context: localizeContext, subscribe: true })
  @state()
  private _localize: LocalizeFunc = (key) => key;

  @property()
  heading = "";

  @property()
  message = "";

  @property({ attribute: "confirm-label" })
  confirmLabel = "";

  /**
   * Optional secondary-action button label. When non-empty a
   * third button renders between Cancel and Confirm; clicking it
   * fires a "secondary" event (same bubbling shape as the
   * "confirm" event) and counts as a decision so the
   * cancel-on-dismiss path doesn't fire. Use it for two-outcome
   * decisions that aren't quite confirm-or-cancel, e.g. Accept
   * versus Reject on a pairing request.
   */
  @property({ attribute: "secondary-label" })
  secondaryLabel = "";

  @property({ type: Boolean })
  destructive = false;

  /**
   * Optional override for the icon rendered in the destructive
   * icon-wrap. Defaults to "alert-outline" (registered locally).
   * If a caller passes a different name they're responsible for
   * having registered it via registerMdiIcons in their own
   * module so wa-icon can resolve the path.
   */
  @property()
  icon = "alert-outline";

  private readonly _dialog = new DialogOpenController(this);

  static styles = [
    voiceStyles,
    modalDialogStyles,
    css`
      :host {
        /* Match base-dialog: contribute no box to the embedder's
           layout (a flex/grid host would otherwise gap around an
           empty item). */
        display: contents;
      }

      voice-base-dialog {
        /* Hosts can widen a specific dialog (e.g. one showing long secret
           keys) by setting --voice-confirm-dialog-width on the element. */
        --width: var(--voice-confirm-dialog-width, 420px);
      }

      .icon-wrap.destructive {
        background: color-mix(in srgb, var(--voice-error), transparent 88%);
        color: var(--voice-error);
      }

      .icon-wrap:not(.destructive) {
        background: var(--voice-tint);
        color: var(--voice-primary);
      }

      .btn--confirm {
        background: var(--voice-primary);
        color: var(--voice-on-primary);
      }

      .btn--confirm:hover {
        background: var(--voice-primary-hover);
      }

      .btn--confirm.destructive {
        background: var(--voice-error);
      }

      .btn--confirm.destructive:hover {
        background: color-mix(in srgb, var(--voice-error), black 10%);
      }

      /* Secondary sits between Cancel and Confirm when the caller
         passes a secondary-label. Visually neutral; the caller
         picks whether the destructive intent lives on the
         primary (Confirm) or the secondary slot via wording. */
      .btn--secondary {
        background: var(--wa-color-surface-lowered);
        color: var(--wa-color-text-normal);
        border: var(--wa-border-width-s) solid var(--wa-color-surface-border);
      }

      .btn--secondary:hover {
        background: var(--wa-color-surface-border);
      }
    `,
  ];

  private _decided = false;

  // Enter confirms, but never a destructive prompt (a stray Enter must not
  // delete). Always bound (the guard lives inside) so this dialog still
  // claims the Enter keydown even when destructive — an unbound
  // ``confirmOnEnter`` would let a stacked opener's own Enter handler act.
  private _confirmOnEnter = () => {
    if (!this.destructive) this._confirm();
  };

  open() {
    this._decided = false;
    this._dialog.open = true;
  }

  close() {
    this._dialog.open = false;
  }

  protected render() {
    return html`
      <voice-base-dialog
        ?open=${this._dialog.open}
        .label=${this.heading}
        .confirmOnEnter=${this._confirmOnEnter}
        @request-close=${this._dialog.onRequestClose}
        @after-hide=${this._onAfterHide}
      >
        <div class="body">
          ${
            this.destructive
              ? html`<div class="icon-wrap destructive">
                  <wa-icon library="mdi" name=${this.icon}></wa-icon>
                </div>`
              : nothing
          }
          <div class="text">
            <slot name="body">${this.message}</slot>
          </div>
        </div>
        <div class="actions">
          <button class="btn btn--cancel" @click=${this.close}>
            ${this._localize("layout.cancel")}
          </button>
          ${
            this.secondaryLabel
              ? html`
                  <button class="btn btn--secondary" @click=${this._secondary}>
                    ${this.secondaryLabel}
                  </button>
                `
              : nothing
          }
          <button
            class="btn btn--confirm ${this.destructive ? "destructive" : ""}"
            @click=${this._confirm}
          >
            ${this.confirmLabel || this.heading}
          </button>
        </div>
      </voice-base-dialog>
    `;
  }

  private _confirm() {
    if (this._decided) return; // a repeated Enter must not dispatch twice
    this._decided = true;
    this.close();
    // composed:false (omitted) so wrappers like
    // a wrapper dialog that re-dispatch this event
    // with enriched detail don't see the *original* event keep
    // bubbling past the wrapper's shadow boundary and fire the
    // outer parent's handler a second time without our detail.
    // Same reasoning applies to ``secondary`` and ``cancel`` below.
    this.dispatchEvent(new CustomEvent("confirm", { bubbles: true }));
  }

  private _secondary() {
    this._decided = true;
    this.close();
    this.dispatchEvent(new CustomEvent("secondary", { bubbles: true }));
  }

  private _onAfterHide() {
    this._dialog.open = false;
    if (!this._decided) {
      this.dispatchEvent(new CustomEvent("cancel", { bubbles: true }));
    }
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "voice-confirm-dialog": VoiceConfirmDialog;
  }
}
