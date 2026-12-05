/**
 * Light or dark, following the system: the page has no settings to pick one.
 *
 * The ESPHome Device Builder toggles ``wa-dark`` / ``wa-light`` on <html>;
 * so does this, and follows the system as it changes.
 */

const QUERY = "(prefers-color-scheme: dark)";

export function prefersDark(): boolean {
  return globalThis.matchMedia?.(QUERY).matches ?? false;
}

export function applyDarkMode(dark: boolean): void {
  document.documentElement.classList.toggle("wa-dark", dark);
  document.documentElement.classList.toggle("wa-light", !dark);
}

/** Call ``listener`` whenever the system's choice changes; returns the
 * function that stops it. */
export function watchDarkMode(listener: (dark: boolean) => void): () => void {
  const media = globalThis.matchMedia?.(QUERY);
  if (!media) return () => undefined;
  const changed = (event: MediaQueryListEvent) => listener(event.matches);
  media.addEventListener("change", changed);
  return () => media.removeEventListener("change", changed);
}
