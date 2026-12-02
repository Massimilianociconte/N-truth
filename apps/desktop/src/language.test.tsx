import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";
import {
  detectInitialLanguage,
  initialUiLanguage,
  LANGUAGE_STORAGE_KEY,
  languageFromLocale,
  loadLanguagePreference,
  saveLanguagePreference,
} from "./language";

function setBrowserLanguage(value: string | undefined): void {
  Object.defineProperty(window.navigator, "language", { value, configurable: true });
}

describe("detectInitialLanguage (pure)", () => {
  it("prefers a saved preference over the browser language", () => {
    expect(detectInitialLanguage({ stored: "en", navigatorLanguage: "it-IT" })).toBe("en");
    expect(detectInitialLanguage({ stored: "it", navigatorLanguage: "en-US" })).toBe("it");
  });

  it.each(["it-IT", "it", "IT", "it-CH", " it-it "])("maps %s to Italian", (locale) => {
    expect(detectInitialLanguage({ stored: null, navigatorLanguage: locale })).toBe("it");
  });

  it.each(["en-US", "en-GB", "fr-FR", "de", "", null, undefined])("maps %s to English", (locale) => {
    expect(detectInitialLanguage({ stored: null, navigatorLanguage: locale })).toBe("en");
  });

  it("ignores an invalid stored value and falls back to the browser", () => {
    expect(detectInitialLanguage({ stored: "fr", navigatorLanguage: "it-IT" })).toBe("it");
    expect(detectInitialLanguage({ stored: "EN", navigatorLanguage: "it-IT" })).toBe("it");
    expect(detectInitialLanguage({ stored: "", navigatorLanguage: "en-US" })).toBe("en");
  });

  it("does not treat languages that merely contain 'it' as Italian", () => {
    expect(languageFromLocale("lt-LT")).toBe("en");
  });
});

describe("language preference storage", () => {
  it("round-trips a valid preference under the ntruth namespace", () => {
    saveLanguagePreference("en");
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en");
    expect(LANGUAGE_STORAGE_KEY.startsWith("ntruth.")).toBe(true);
    expect(loadLanguagePreference()).toBe("en");
  });

  it("returns null for a corrupt stored value", () => {
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "klingon");
    expect(loadLanguagePreference()).toBeNull();
  });

  it("falls back without throwing when storage is blocked", () => {
    const blocked = {
      getItem: () => {
        throw new Error("SecurityError");
      },
      setItem: () => {
        throw new Error("QuotaExceededError");
      },
    };
    expect(loadLanguagePreference(blocked)).toBeNull();
    expect(() => saveLanguagePreference("it", blocked)).not.toThrow();
  });
});

describe("initial UI language in the app", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  });
  afterEach(() => {
    // Restore the suite-wide pin from test/setup.ts.
    setBrowserLanguage("it-IT");
  });

  it("uses the browser language when nothing is saved", () => {
    setBrowserLanguage("en-US");
    expect(initialUiLanguage()).toBe("en");
    render(<App />);
    expect(screen.getByRole("heading", { name: "Settle the design before you count n." })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("en");
    expect(document.title).toBe("N-Truth · Local scientific review");
  });

  it("starts in Italian for an Italian browser", () => {
    setBrowserLanguage("it-IT");
    render(<App />);
    expect(screen.getByRole("heading", { name: "Chiarisci il disegno prima di contare l’n." })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("it");
  });

  it("restores a saved English preference even on an Italian browser", () => {
    setBrowserLanguage("it-IT");
    window.localStorage.setItem(LANGUAGE_STORAGE_KEY, "en");
    render(<App />);
    expect(screen.getByRole("heading", { name: "Settle the design before you count n." })).toBeInTheDocument();
  });

  it("saves the choice made with the language toggle", () => {
    render(<App />);
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Switch interface to English" }));
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    fireEvent.click(screen.getByRole("button", { name: "Passa l'interfaccia in italiano" }));
    expect(window.localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("it");
  });
});
