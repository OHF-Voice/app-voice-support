/**
 * The page's two pages, each at its own path under the base (``/settings``,
 * ``/debug``), so a reload or a bookmark lands where it was. The server
 * answers any path that is not a file with the page (``ui/server.py``).
 */
import { stripBase, withBase } from "./base-path.js";

export type Page = "settings" | "debug";

/** In the order the navigation shows them; the first is the default. */
export const PAGES: readonly Page[] = ["settings", "debug"];

/** The page a path is for: the default for the base itself and for
 * anything it does not know. */
export function pageFromPath(pathname: string): Page {
  const path = stripBase(pathname).replace(/^\/+|\/+$/g, "");
  return (PAGES as readonly string[]).includes(path) ? (path as Page) : PAGES[0];
}

export function pagePath(page: Page): string {
  return withBase(`/${page}`);
}
