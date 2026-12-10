/** Risultato del disegno: frasi fisse del motore (solo in italiano) rese in inglese, stato complessivo in parole semplici. */

import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ReportBundleV8View } from "./App";
import canonicalFixture from "./test-fixtures/quick-design-v8-canonical.json";
import type { QuickDesignV8Response } from "./types";

function canonicalResponse(): QuickDesignV8Response {
  return {
    planned_design: structuredClone(canonicalFixture.response.planned_design),
    report: structuredClone(canonicalFixture.response.report_bundle),
    artifacts: structuredClone(canonicalFixture.response.artifacts),
    contract: { code: "PRD_V8", version: "8.0.0", strategy_module_status: "HANDOFF_ONLY" },
  } as unknown as QuickDesignV8Response;
}

describe("ReportBundleV8View language", () => {
  it("shows the engine's Italian-only scope sentence in English", () => {
    render(<ReportBundleV8View result={canonicalResponse()} language="en" />);
    expect(
      screen.getByText(
        "N-Truth assessed a plan and the available evidence; it did not observe the execution and does not present planned facts as things that happened.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/ha valutato un piano/)).not.toBeInTheDocument();
    const status = screen.getByRole("region", { name: "Overall report status" });
    expect(within(status).getByText("Partial: some information is missing and you can add it.")).toBeInTheDocument();
    // Il valore tipizzato resta visibile come token tecnico.
    expect(within(status).getByText("PARTIAL_WITH_ACTIONABLE_GAPS")).toBeInTheDocument();
  });

  it("keeps the original sentence in Italian", () => {
    render(<ReportBundleV8View result={canonicalResponse()} language="it" />);
    expect(screen.getByText(/^N-Truth ha valutato un piano e le evidenze disponibili/)).toBeInTheDocument();
    const status = screen.getByRole("region", { name: "Stato complessivo del report" });
    expect(within(status).getByText("Parziale: mancano informazioni che puoi aggiungere.")).toBeInTheDocument();
  });
});
