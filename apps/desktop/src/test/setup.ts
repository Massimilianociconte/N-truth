import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom reports "en-US". The suite was written against the Italian interface,
// so every test runs as if the browser were Italian unless it overrides this
// itself (see language.test.tsx). Defined at module scope so that
// vi.restoreAllMocks() in a test file cannot undo it.
Object.defineProperty(window.navigator, "language", {
  value: "it-IT",
  configurable: true,
});

afterEach(() => {
  cleanup();
  // The workspace autosaves a debounced checkpoint (400 ms) and restores it on
  // mount: a slow test could otherwise leak its session into the next one.
  // Clearing localStorage also drops any saved UI-language preference.
  window.localStorage.clear();
  window.sessionStorage.clear();
});
