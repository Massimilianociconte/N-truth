/** Strumenti autonomi nella navigazione: raggiungibili senza progetto, lingua, rimando dal wizard. */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";

vi.stubGlobal("scrollTo", vi.fn());
Element.prototype.scrollIntoView = vi.fn();

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("tool sections in the sidebar", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.stubGlobal("scrollTo", vi.fn());
    window.history.replaceState({}, "", "/");
  });

  it("are reachable without a project while project sections stay disabled", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new Error("offline"));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const nav = screen.getByRole("navigation");
    const tools = within(nav).getByRole("group", { name: "Strumenti" });
    const buttons = within(tools).getAllByRole("button");
    expect(buttons.map((button) => button.textContent)).toEqual(["Potenza", "Piano in vivo", "Controlla un articolo"]);
    for (const button of buttons) expect(button).not.toHaveAttribute("aria-disabled");
    expect(within(nav).getByRole("button", { name: "Esperimenti" })).toHaveAttribute("aria-disabled", "true");
    expect(within(nav).getByText(/Gli strumenti funzionano sempre/)).toBeInTheDocument();

    fireEvent.click(within(tools).getByRole("button", { name: "Potenza" }));
    expect(screen.getByRole("heading", { name: "Potenza e numerosità" })).toBeVisible();
    expect(within(tools).getByRole("button", { name: "Potenza" })).toHaveAttribute("aria-current", "page");

    fireEvent.click(within(tools).getByRole("button", { name: "Piano in vivo" }));
    expect(screen.getByRole("heading", { name: "Piano in vivo" })).toBeVisible();
    fireEvent.click(within(tools).getByRole("button", { name: "Controlla un articolo" }));
    expect(screen.getByRole("heading", { name: "Controlla un articolo" })).toBeVisible();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Controlla un articolo" })).toHaveFocus());

    // Nessuno strumento chiama il motore solo perché è stato aperto.
    const toolCalls = fetchMock.mock.calls.filter(([input]) => /\/v1\/(power|prospective\/in-vivo|forensics)/.test(String(input)));
    expect(toolCalls).toHaveLength(0);
  });

  it("keeps what you typed when you switch section and come back", () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    render(<App />);
    const tools = within(screen.getByRole("navigation")).getByRole("group", { name: "Strumenti" });
    fireEvent.click(within(tools).getByRole("button", { name: "Potenza" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Unità sperimentale/ }), { target: { value: "topo" } });
    fireEvent.click(within(tools).getByRole("button", { name: "Piano in vivo" }));
    fireEvent.click(within(tools).getByRole("button", { name: "Potenza" }));
    expect(screen.getByRole("textbox", { name: /Unità sperimentale/ })).toHaveValue("topo");
  });

  it("switch language together with the rest of the interface", () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    render(<App />);
    fireEvent.click(within(screen.getByRole("navigation")).getByRole("button", { name: "Potenza" }));
    fireEvent.click(screen.getByRole("button", { name: "Switch interface to English" }));
    const tools = within(screen.getByRole("navigation")).getByRole("group", { name: "Tools" });
    expect(within(tools).getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Power",
      "In-vivo plan",
      "Check a paper",
    ]);
    expect(screen.getByRole("heading", { name: "Power and sample size" })).toBeVisible();
    expect(screen.getByText("Result to be confirmed with a biostatistician; N-Truth does not recommend tests.")).toBeInTheDocument();
  });

  it("opens a tool directly from ?view= without a project", () => {
    window.history.replaceState({}, "", "/?view=papercheck");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    render(<App />);
    expect(screen.getByRole("heading", { name: "Controlla un articolo" })).toBeVisible();
  });

  it("sends in-vivo units from the guided wizard to the in-vivo plan", async () => {
    window.history.replaceState({}, "", "/?wizard=5");
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/v1/health")) return jsonResponse({ status: "ok", version: "test" });
      if (url === "/v8/quick-design/build-submission")
        return jsonResponse(
          {
            detail: [
              {
                type: "guided_template_in_vivo_units",
                loc: ["body", "draft"],
                msg: "in vivo units",
                ctx: {
                  template_id: "simple_cell_culture",
                  fields: ["planned_unit_type"],
                  terms: ["dam"],
                  planning_aid: "CLI `ntruth plan-in-vivo`, API POST /v1/prospective/in-vivo/plan",
                  message_it: "Questo modello guidato vale solo per colture cellulari (simple_cell_culture).",
                  message_en: "This guided template is for cell cultures only (simple_cell_culture).",
                },
              },
            ],
          },
          422,
        );
      throw new Error(`unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const dialog = await screen.findByRole("dialog");
    const change = (name: string, value: string) =>
      fireEvent.change(within(dialog).getByRole("textbox", { name }), { target: { value } });
    change("Unità che conti nel piano", "dam");
    for (const index of [1, 2]) {
      change(`Gruppo ${index}`, `g${index}`);
      change(`Coorte del gruppo ${index}`, `c${index}`);
      change(`Livello del fattore nel gruppo ${index}`, `l${index}`);
    }
    fireEvent.click(within(dialog).getByRole("button", { name: "Mostra l’anteprima da controllare" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("Questo percorso guidato è per colture cellulari");
    expect(alert).toHaveTextContent("(dam)");
    expect(alert).not.toHaveTextContent("Il calcolo non è stato completato");
    expect(within(alert).getByText(/guided_template_in_vivo_units/)).toBeInTheDocument();

    fireEvent.click(within(alert).getByRole("button", { name: "Apri il piano in vivo" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Piano in vivo" })).toBeVisible();
  });
});
