/**
 * Applies the Web Awesome theme to the document, as the ESPHome Device
 * Builder does (esphome/device-builder-frontend, Apache-2.0): the theme's
 * layers in one ``<style>``, then Home Assistant's surface and text colors
 * mapped onto Web Awesome's, so the page looks like the rest of Home
 * Assistant around it. The brand variant (``wa-brand-blue``) is on <html>
 * in index.html, with the palette.
 *
 * Imported once, by the entrypoint, before any component renders.
 */
import { getWaThemeCssText } from "./theme.js";

function applyWaTheme(): void {
  const style = document.createElement("style");
  style.id = "wa-theme";
  style.textContent = getWaThemeCssText();
  document.head.appendChild(style);
}

function applyVoiceTokens(): void {
  const style = document.createElement("style");
  style.id = "voice-tokens";
  style.textContent = `
    :root {
      --wa-tooltip-background-color: var(--wa-color-surface-raised);
      --wa-tooltip-border-color: var(--wa-color-surface-border);
      --wa-tooltip-content-color: var(--wa-color-text-normal);
      --wa-tooltip-font-size: var(--wa-font-size-2xs);
    }
    .wa-light {
      --wa-color-surface-default: var(--primary-background-color, #fafafa);
      --wa-color-surface-raised: var(--card-background-color, #ffffff);
      --wa-color-surface-lowered: var(--secondary-background-color, #e5e5e5);
      --wa-color-surface-border: var(--divider-color, rgba(0, 0, 0, 0.12));
      --wa-color-text-normal: var(--primary-text-color, #141414);
      --wa-color-text-quiet: var(--secondary-text-color, #5e5e5e);
    }
    .wa-dark {
      --wa-color-surface-default: var(--primary-background-color, #111111);
      --wa-color-surface-raised: var(--card-background-color, #1c1c1c);
      --wa-color-surface-lowered: color-mix(in oklch, var(--primary-background-color, #111111) 50%, black);
      --wa-color-surface-border: var(--divider-color, rgba(225, 225, 225, 0.12));
      --wa-color-text-normal: var(--primary-text-color, #e1e1e1);
      --wa-color-text-quiet: var(--secondary-text-color, #9b9b9b);
    }
  `;
  document.head.appendChild(style);
}

applyWaTheme();
applyVoiceTokens();
