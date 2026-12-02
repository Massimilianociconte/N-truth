import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ReportedStatisticsList } from "./App";
import type { ProcessFact } from "./types";

const provenance = { origin: "explicit", evidence_ids: ["ev-1"] } as unknown as ProcessFact["provenance"];

function process(kind: string, detail: string): ProcessFact {
  return { id: `prc-${kind}`, kind, detail, evidence_ids: ["ev-1"], provenance };
}

describe("ReportedStatisticsList", () => {
  it("renders only the reported-statistics findings and links their evidence", () => {
    const onSelectEvidence = vi.fn();
    render(
      <ReportedStatisticsList
        language="it"
        onSelectEvidence={onSelectEvidence}
        processes={[
          process("blinding", "blinded"),
          process("reported_statistic_decision_error", "t(18) = 1.20, p = 0.03: p ricalcolato 0.2457"),
          process("reported_df_exceeds_declared_units", "F(1, 98): almeno 100 osservazioni, 20 madri"),
        ]}
      />,
    );
    expect(screen.getByText(/Statistiche riportate da verificare \(2\)/)).toBeTruthy();
    expect(screen.getByText("Errore di decisione")).toBeTruthy();
    expect(screen.getByText("Gradi di libertà oltre le unità dichiarate")).toBeTruthy();
    expect(screen.queryByText(/blinded/)).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "Mostra nel testo" })[0]);
    expect(onSelectEvidence).toHaveBeenCalledWith("ev-1");
  });

  it("renders nothing without findings", () => {
    const { container } = render(
      <ReportedStatisticsList language="en" processes={[process("pooling", "pooled")]} />,
    );
    expect(container.innerHTML).toBe("");
  });
});
