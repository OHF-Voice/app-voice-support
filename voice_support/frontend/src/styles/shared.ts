// From the ESPHome Device Builder frontend (esphome/device-builder-frontend, Apache-2.0).
/**
 * Shared CSS styles for the app's page (from the ESPHome Device Builder).
 *
 * Only brand tokens live here.
 * For typography, spacing, borders, shadows, and transitions use the
 * WebAwesome design tokens directly:  --wa-font-size-*, --wa-space-*,
 * --wa-border-radius-*, --wa-shadow-*, --wa-transition-*, etc.
 */
import { css } from "lit";

/** Dim a host held inert while its content is being replaced. */
export const heldStyles = css`
  :host([inert]) {
    opacity: 0.6;
  }
`;

/** Brand colors and design tokens. */
export const voiceStyles = css`
  :host {
    /* ─── Brand colors ───
       The raw palette (--voice-primary, --voice-on-primary, and the
       --voice-success/warning/error/offline status colors) is the single
       source in index.html — each is an HA theme var with a fallback. Here we
       derive the brand variants from --voice-primary so they track it. */
    --voice-primary-hover: color-mix(in srgb, var(--voice-primary), black 10%);
    --voice-primary-light: color-mix(in srgb, var(--voice-primary) 12%, transparent);
    --voice-secondary: color-mix(in srgb, var(--voice-primary), black 8%);

    /* Keyboard focus ring, defined once so every :focus-visible glow
       stays consistent. Two sizes: the default 3px ring for inputs /
       fields, and a 2px "tight" ring for compact controls (chips,
       pills, icon buttons). Used as the full box-shadow value. */
    --voice-focus-ring: 0 0 0 3px
      color-mix(in srgb, var(--voice-primary), transparent 80%);
    --voice-focus-ring-tight: 0 0 0 2px
      color-mix(in srgb, var(--voice-primary), transparent 70%);

    /* Outline sibling of the rings, for :focus-visible on plain
       controls. Used as the full outline value; outline-offset stays
       per site. */
    --voice-focus-outline: 2px solid var(--voice-primary);

    /* Hover affordance for clickable rows / cards / option tiles: a primary
       ring plus the focus-ring glow, matching a focused input. Bundled into
       one box-shadow (inset ring + outer glow) so a :hover only sets
       box-shadow + border-color: transparent — no per-site border juggling. */
    --voice-hover-ring:
      inset 0 0 0 var(--wa-border-width-s) var(--voice-primary), var(--voice-focus-ring);

    /* Elevation glow for raised primary action buttons (save, add,
       etc.); rest + hover pair so the lift on hover stays consistent.
       Bigger floating surfaces (the FAB, the round add-device badge)
       keep their own larger, multi-layer shadows. Used as the full
       box-shadow value. */
    --voice-primary-shadow: 0 2px 8px
      color-mix(in srgb, var(--voice-primary), transparent 50%);
    --voice-primary-shadow-hover: 0 4px 14px
      color-mix(in srgb, var(--voice-primary), transparent 35%);

    /* Translucent primary tints for hover / selected / active state
       backgrounds and borders, defined once so the dozens of these
       across the app stop drifting between 80–96% opacity. Three fill
       intensities (faint hover wash → standard hover/selected → strong
       hover-on-active) and two border weights. Specials that aren't
       generic state tints (the table highlight-glow, the yaml mark,
       the mixed-checkbox fill, muted primary text) keep their own
       inline values. */
    --voice-tint-faint: color-mix(in srgb, var(--voice-primary), transparent 95%);
    --voice-tint: color-mix(in srgb, var(--voice-primary), transparent 90%);
    --voice-tint-strong: color-mix(in srgb, var(--voice-primary), transparent 82%);
    --voice-tint-border: color-mix(in srgb, var(--voice-primary), transparent 65%);
    --voice-tint-border-strong: color-mix(in srgb, var(--voice-primary), transparent 45%);

    /* ─── Layout ─── */
    --voice-header-height: 56px;
    --voice-footer-height: 20px;
    /* Footprints of the header's leading logo and trailing kebab button.
       The dashboard's stack bars center their icons/chevrons in the same
       boxes so the columns line up with the header by construction. */
    --voice-header-logo-box: 44px;
    --voice-header-action-box: 37px;
    /* Height shared by the toolbar's interactive controls (search input,
       view-toggle, facet pills, clear-filters) so the search row stays
       pixel-aligned from one source. */
    --voice-control-height: 36px;
    /* Shared action-button padding; 18px has no spacing-scale token. */
    --voice-button-padding: var(--wa-space-xs) 18px;

    font-family: var(--wa-font-family-body);
  }

  /* Compact the header on narrow viewports. 870px is HA's
     sidebar-collapse breakpoint, so embedded in the HA panel this
     fires exactly when HA swaps to its own 40px top bar — matching
     its height avoids a chunky doubled-up bar. Defined on the shared
     token so the header element, the content-area height calcs, the
     actions-menu top offset, and the dashboard toolbar's sticky top
     all shrink together. */
  @media (max-width: 870px) {
    :host {
      --voice-header-height: 40px;
      --voice-header-logo-box: 32px;
    }
  }

  /* ─── Custom wa-button variants ─── */

  /* variant="primary": solid --voice-secondary background, white text */
  wa-button[variant="primary"]::part(base) {
    background-color: var(--voice-secondary);
    border-color: var(--voice-secondary);
    color: var(--voice-on-primary);
  }

  wa-button[variant="primary"]::part(base):hover {
    background-color: color-mix(in srgb, var(--voice-secondary), black 10%);
    border-color: color-mix(in srgb, var(--voice-secondary), black 10%);
  }

  /* variant="light": --voice-primary-light background, --voice-primary text */
  wa-button[variant="light"]::part(base) {
    background-color: var(--voice-primary-light);
    color: var(--voice-primary);
  }

  wa-button[variant="light"]::part(base):hover {
    background-color: color-mix(in srgb, var(--voice-primary-light), black 5%);
  }

  /* ─── Ghost icon button ───
     Transparent icon-only button for headers and toolbars; the box,
     hover, pressed, and disabled states live here so the per-site copies
     in the page, editor, and navigator shadow roots stay in sync. Call
     sites keep only their real differences, such as icon size, fixed
     dimensions, and margin. */
  .ghost-icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border: none;
    background: transparent;
    color: var(--voice-primary);
    padding: 2px 4px;
    border-radius: 4px;
    cursor: pointer;
  }

  /* Exclude the pressed state, whose filled background would otherwise be
     out-specified by this hover rule and disappear while hovered. */
  .ghost-icon-btn:hover:not(:disabled):not([aria-pressed="true"]) {
    background: var(--voice-tint-border);
  }

  .ghost-icon-btn[aria-pressed="true"] {
    background: var(--voice-primary);
    color: var(--voice-on-primary);
  }

  .ghost-icon-btn:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }

  /* ─── Inline markdown rendering ─── */
  /* Used by util/markdown.ts for links and inline code inside any
     description (config field, board, component, section). */
  .md-link {
    color: var(--voice-primary);
    text-decoration: underline;
  }

  .md-link:hover {
    text-decoration: none;
  }

  .md-code {
    font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
    font-size: 0.92em;
    padding: 0 var(--wa-space-2xs);
    border-radius: var(--wa-border-radius-s);
    background: var(--wa-color-surface-lowered);
    color: var(--wa-color-text-normal);
    /* Keep long path-like code from breaking the line awkwardly. */
    word-break: break-word;
  }
`;

/** Common layout helpers. */
export const layoutStyles = css`
  .page-content {
    padding: var(--wa-space-l);
    max-width: 1200px;
    margin: 0 auto;
  }

  .card-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
    gap: var(--wa-space-m);
  }

  .flex-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
  }

  .flex-col {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
  }

  .spacer {
    flex: 1;
  }
`;
