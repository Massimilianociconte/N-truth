/**
 * Lingua dell'interfaccia (ADR-0020).
 *
 * Ordine di scelta all'avvio:
 *   1. preferenza salvata dall'utente (toggle IT/EN), se valida;
 *   2. altrimenti `it` se la lingua del browser inizia con "it", altrimenti `en`.
 *
 * La preferenza vive solo in localStorage su questa macchina, con la stessa
 * convenzione del checkpoint: chiave `ntruth.*`, ogni accesso in try/catch,
 * mai un errore che blocca l'app. Solo il toggle esplicito scrive la preferenza.
 */

export type UiLanguage = "it" | "en";

export const LANGUAGE_STORAGE_KEY = "ntruth.ui_language.v1";

export function isUiLanguage(value: unknown): value is UiLanguage {
  return value === "it" || value === "en";
}

/** Mappa un tag BCP 47 (es. "it-IT", "en-US") su una lingua supportata. */
export function languageFromLocale(locale: string | null | undefined): UiLanguage {
  return typeof locale === "string" && locale.trim().toLowerCase().startsWith("it") ? "it" : "en";
}

/** Scelta pura e testabile: nessun accesso a window/navigator/storage. */
export function detectInitialLanguage({
  stored,
  navigatorLanguage,
}: {
  stored?: string | null;
  navigatorLanguage?: string | null;
}): UiLanguage {
  if (isUiLanguage(stored)) return stored;
  return languageFromLocale(navigatorLanguage);
}

export function loadLanguagePreference(storage?: Pick<Storage, "getItem"> | null): UiLanguage | null {
  try {
    const source = storage === undefined ? window.localStorage : storage;
    const value = source?.getItem(LANGUAGE_STORAGE_KEY) ?? null;
    return isUiLanguage(value) ? value : null;
  } catch {
    return null;
  }
}

export function saveLanguagePreference(
  language: UiLanguage,
  storage?: Pick<Storage, "setItem"> | null,
): void {
  try {
    const target = storage === undefined ? window.localStorage : storage;
    target?.setItem(LANGUAGE_STORAGE_KEY, language);
  } catch {
    // Storage bloccato o pieno: la lingua resta valida per questa sessione.
  }
}

function browserLanguage(): string | null {
  try {
    return typeof navigator === "undefined" ? null : navigator.language ?? null;
  } catch {
    return null;
  }
}

/** Lingua iniziale dell'app, letta dall'ambiente reale del browser. */
export function initialUiLanguage(): UiLanguage {
  return detectInitialLanguage({
    stored: loadLanguagePreference(),
    navigatorLanguage: browserLanguage(),
  });
}
