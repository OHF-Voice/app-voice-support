/**
 * Localization, as the ESPHome Device Builder does it (esphome/device-builder-
 * frontend, Apache-2.0), trimmed to what this page needs: keys in dot
 * notation into ``translations/<locale>.json``, ``{name}`` placeholders, and
 * ICU syntax (plurals) through intl-messageformat.
 *
 * English is the only locale so far. A translation is one more JSON file
 * beside it and one more entry in ``LOCALES``.
 */
import { IntlMessageFormat } from "intl-messageformat";

import enMessages from "../translations/en.json";

export type LocalizeFunc = (
  key: string,
  values?: Record<string, string | number>
) => string;

type Messages = Record<string, unknown>;

const LOCALES: Record<string, Messages> = { en: enMessages as Messages };

const BASE_LOCALE = "en";

const ICU_PATTERN = /\{\s*\w+\s*,\s*(?:plural|selectordinal|select|number)\b/;

/** The browser's language when there is a translation for it, else English. */
export function activeLocale(languages: readonly string[] = navigator.languages): string {
  for (const language of languages) {
    const tag = language.toLowerCase();
    if (tag in LOCALES) return tag;
    const base = tag.split("-", 1)[0];
    if (base in LOCALES) return base;
  }
  return BASE_LOCALE;
}

function resolve(messages: Messages, key: string): string | undefined {
  let current: unknown = messages;
  for (const part of key.split(".")) {
    if (current === null || typeof current !== "object") return undefined;
    current = (current as Messages)[part];
  }
  return typeof current === "string" ? current : undefined;
}

export function makeLocalize(locale: string = BASE_LOCALE): LocalizeFunc {
  const messages = LOCALES[locale] ?? LOCALES[BASE_LOCALE];
  const cache = new Map<string, IntlMessageFormat>();

  return (key, values) => {
    const template = resolve(messages, key) ?? resolve(LOCALES[BASE_LOCALE], key) ?? key;
    if (!values) return template;
    if (ICU_PATTERN.test(template)) {
      try {
        let format = cache.get(template);
        if (!format) {
          format = new IntlMessageFormat(template, locale);
          cache.set(template, format);
        }
        return String(format.format(values));
      } catch {
        return template;
      }
    }
    return template.replace(/\{(\w+)\}/g, (match, name: string) =>
      name in values ? String(values[name]) : match
    );
  };
}

export const defaultLocalize: LocalizeFunc = makeLocalize(BASE_LOCALE);
