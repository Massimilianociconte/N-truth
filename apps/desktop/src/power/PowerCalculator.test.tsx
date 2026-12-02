/** Schermata Potenza: forma delle chiamate, risultati, blocchi del motore, curva e lingua. */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SimplePowerResult } from "../toolsApi";
import { PowerCalculator } from "./PowerCalculator";
import { loadLastPowerCalculation } from "./powerLink";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const powerResult: SimplePowerResult = {
  ok: true,
  mode: "A_PRIORI",
  family: "T_TWO_SAMPLE",
  required_total_eu: 52,
  required_per_group: [26, 26],
  required_total_with_dropout: 58,
  experimental_unit: "topo",
  achieved_power: 0.807,
  target_power: 0.8,
  effect: 0.8,
  effect_scale: "d",
  alpha: 0.05,
  alpha_effective: 0.05,
  method: "NONCENTRAL_T",
  noncentrality: 2.88,
  critical_value: 2.0086,
  degrees_of_freedom: [50],
  summary: {
    it: "Servono 52 topo analizzabili (26 per gruppo) per rilevare d = 0,8.",
    en: "52 analysable topo (26 per group) are needed to detect d = 0.8.",
  },
  warnings: [{ it: "N è il numero di unità analizzabili.", en: "N is the number of analysable units." }],
  assumptions: [],
  sensitivity_table: [
    { effect: 0.6, power: 0.8, n_total: 90, n_per_group: [45, 45], n_with_dropout: 100 },
    { effect: 0.8, power: 0.8, n_total: 52, n_per_group: [26, 26], n_with_dropout: 58 },
  ],
  plan: null,
  request_digest: "abcdef0123456789abcdef",
  strategy: "HANDOFF_ONLY",
  scientific_validation_status: "not_performed",
  input_mode: "HUMAN_DECLARED_SIMPLE",
};

const curveBody = {
  power_curve: {
    ok: true,
    curve: {
      family: "T_TWO_SAMPLE",
      axis: "SAMPLE_SIZE",
      x_label: "n per group",
      tail: "TWO_SIDED",
      alpha: 0.05,
      target_power: 0.8,
      points: [
        { x: 8, n_total: 16, n_per_group: [8, 8], effect: 0.8, power: 0.33 },
        { x: 26, n_total: 52, n_per_group: [26, 26], effect: 0.8, power: 0.807 },
        { x: 52, n_total: 104, n_per_group: [52, 52], effect: 0.8, power: 0.99 },
      ],
      strategy: "HANDOFF_ONLY",
      scientific_validation_status: "not_performed",
    },
    warnings: [],
    request_digest: "abcdef0123456789abcdef",
    strategy: "HANDOFF_ONLY",
    scientific_validation_status: "not_performed",
  },
  strategy: "HANDOFF_ONLY",
  input_mode: "HUMAN_DECLARED_SIMPLE",
};

function routeFetch(overrides: Record<string, () => Response> = {}) {
  return vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
    const url = String(input);
    if (overrides[url]) return overrides[url]();
    if (url === "/v1/power/calculate")
      return jsonResponse({
        required_total_eu: 52,
        required_per_group: [26, 26],
        required_total_with_dropout: 58,
        power_result: powerResult,
        strategy: "HANDOFF_ONLY",
        input_mode: "HUMAN_DECLARED_SIMPLE",
      });
    if (url === "/v1/power/curve") return jsonResponse(curveBody);
    if (url === "/v1/power/justification")
      return jsonResponse({
        justification: {
          markdown_it: "## Giustificazione\n\nServono 52 topi analizzabili.",
          markdown_en: "## Justification\n\n52 analysable mice are needed.",
          text_it: "Giustificazione. Servono 52 topi analizzabili.",
          text_en: "Justification. 52 analysable mice are needed.",
          references: ["Cohen J. 1988"],
          software: "N-Truth",
          strategy: "HANDOFF_ONLY",
          scientific_validation_status: "not_performed",
        },
        required_total_eu: 52,
        required_total_with_dropout: 58,
        strategy: "HANDOFF_ONLY",
        input_mode: "HUMAN_DECLARED_SIMPLE",
      });
    if (url === "/v1/power/effect-size")
      return jsonResponse({
        effect_size: {
          value: -0.8,
          planning_value: 0.8,
          scale: "d",
          method: "D_FROM_MEANS",
          formula: "d = (m1 - m2) / s_pooled",
          formula_name: { it: "d di Cohen dalle medie", en: "Cohen's d from means" },
          warnings: [{ it: "Le stime pubblicate tendono a essere gonfiate.", en: "Published estimates tend to be inflated." }],
          details: { s_pooled: 2.5 },
        },
        strategy: "HANDOFF_ONLY",
        input_mode: "HUMAN_DECLARED_SIMPLE",
      });
    throw new Error(`unexpected request: ${url}`);
  });
}

const textbox = (name: string | RegExp) => screen.getByRole("textbox", { name });

function fillTwoGroupCase() {
  fireEvent.change(textbox(/Unità sperimentale/), { target: { value: "topo" } });
  fireEvent.click(within(screen.getByRole("group", { name: /assegnato in modo indipendente/ })).getByRole("radio", { name: "Sì" }));
  fireEvent.change(textbox(/^Valore dell'effetto/), { target: { value: "0,8" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Da dove viene questo valore" }), { target: { value: "DECLARED_SESOI" } });
  fireEvent.change(textbox(/Perché questo valore/), { target: { value: "Differenza minima rilevante per il fenotipo." } });
  fireEvent.change(textbox(/Perdite previste/), { target: { value: "10" } });
}

describe("PowerCalculator", () => {
  beforeEach(() => {
    // jsdom non implementa gli URL di Blob: servono per i download.
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("asks the independence question with no answer preselected and shows the disclaimer", () => {
    vi.stubGlobal("fetch", routeFetch());
    render(<PowerCalculator language="it" active />);
    expect(screen.getByRole("heading", { name: "Potenza e numerosità" })).toBeInTheDocument();
    expect(screen.getByText("Risultato da confermare con un biostatistico; N-Truth non consiglia test.")).toBeInTheDocument();
    const question = screen.getByRole("group", { name: /assegnato in modo indipendente/ });
    for (const radio of within(question).getAllByRole("radio")) expect(radio).not.toBeChecked();
    // Il nome semplice è primario, l'id tecnico secondario.
    expect(screen.getByRole("option", { name: "Confronto tra due gruppi indipendenti (t)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Sopravvivenza (log-rank)" })).toBeInTheDocument();
    expect(screen.getByText("T_TWO_SAMPLE")).toHaveClass("tech-token");
  });

  it("does not call the engine until the independence question is answered", () => {
    const fetchMock = routeFetch();
    vi.stubGlobal("fetch", fetchMock);
    render(<PowerCalculator language="it" active />);
    fireEvent.click(screen.getByRole("button", { name: "Calcola" }));
    expect(screen.getByText("Rispondi sì o no: la risposta serve al calcolo.")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("posts the exact SimplePowerRequest and shows N, per group and to-enrol numbers", async () => {
    const fetchMock = routeFetch();
    vi.stubGlobal("fetch", fetchMock);
    render(<PowerCalculator language="it" active />);
    fillTwoGroupCase();
    fireEvent.click(screen.getByRole("button", { name: "Calcola" }));

    const result = await screen.findByRole("region", { name: "Risultato" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/v1/power/calculate");
    expect(init?.method).toBe("POST");
    const body = JSON.parse(String(init?.body));
    expect(body).toEqual({
      family: "T_TWO_SAMPLE",
      mode: "A_PRIORI",
      tail: "TWO_SIDED",
      alpha: 0.05,
      power: 0.8,
      allocation_ratio: 1,
      dropout: 0.1,
      multiplicity_m: 1,
      experimental_unit: "topo",
      treatment_assigned_independently: true,
      language: "it",
      effect: 0.8,
      effect_source: "DECLARED_SESOI",
      effect_rationale: "Differenza minima rilevante per il fenotipo.",
    });

    const numbers = within(result).getAllByRole("definition");
    expect(numbers.map((item) => item.textContent)).toEqual(expect.arrayContaining(["52", "26", "58"]));
    expect(within(result).getByText("Da arruolare (con dropout)")).toBeInTheDocument();
    expect(within(result).getByText(/Servono 52 topo analizzabili/)).toBeInTheDocument();
    expect(within(result).getByText("N è il numero di unità analizzabili.")).toBeInTheDocument();
    expect(within(result).getByRole("columnheader", { name: "Da arruolare" })).toBeInTheDocument();
    expect(within(result).getByText(/non approva il disegno/)).toBeInTheDocument();
    // HANDOFF_ONLY resta visibile come valore tipato nei dettagli tecnici.
    expect(within(result).getByText("HANDOFF_ONLY")).toHaveClass("tech-token");

    // Il calcolo a priori resta disponibile per il piano in vivo.
    expect(loadLastPowerCalculation()?.result.required_per_group).toEqual([26, 26]);
  });

  it("draws the curve as an accessible SVG with a data-table fallback", async () => {
    const fetchMock = routeFetch();
    vi.stubGlobal("fetch", fetchMock);
    render(<PowerCalculator language="it" active />);
    fillTwoGroupCase();
    fireEvent.click(screen.getByRole("button", { name: "Calcola" }));

    const chart = await screen.findByRole("img", { name: /Curva di potenza/ });
    expect(chart.getAttribute("aria-label")).toContain("obiettivo 80%");
    const curveCall = fetchMock.mock.calls.find(([input]) => String(input) === "/v1/power/curve");
    const curveBodySent = JSON.parse(String(curveCall?.[1]?.body));
    expect(curveBodySent).toMatchObject({ axis: "SAMPLE_SIZE", n_start: 8, n_stop: 52, effect: 0.8, family: "T_TWO_SAMPLE" });
    expect(curveBodySent.points).toBeLessThanOrEqual(25);

    const table = screen.getByRole("table", { name: "Potenza per ciascun N della curva" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4);
    expect(within(rows[2]).getByText("26")).toBeInTheDocument();
    expect(within(rows[2]).getByText(/80,7/)).toBeInTheDocument();
  });

  it("shows the engine's plain gate message when the API blocks", async () => {
    vi.stubGlobal(
      "fetch",
      routeFetch({
        "/v1/power/calculate": () =>
          jsonResponse(
            {
              detail: {
                code: "eu_gate_denied",
                message_it: "Il trattamento non è assegnato in modo indipendente: N non si può contare su questa unità.",
                message_en: "The treatment is not assigned independently: N cannot be counted on this unit.",
                missing_fields: [],
              },
            },
            409,
          ),
      }),
    );
    render(<PowerCalculator language="it" active />);
    fillTwoGroupCase();
    fireEvent.click(within(screen.getByRole("group", { name: /assegnato in modo indipendente/ })).getByRole("radio", { name: "No" }));
    fireEvent.click(screen.getByRole("button", { name: "Calcola" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Il calcolo si ferma a un controllo");
    expect(alert).toHaveTextContent("N non si può contare su questa unità.");
    expect(within(alert).getByText("eu_gate_denied")).toHaveClass("tech-token");
  });

  it("lists missing fields from a 422 block in plain words", async () => {
    vi.stubGlobal(
      "fetch",
      routeFetch({
        "/v1/power/calculate": () =>
          jsonResponse(
            {
              detail: {
                code: "missing_rationale",
                message_it: "Manca la motivazione dell'effetto.",
                message_en: "The rationale for the effect is missing.",
                missing_fields: ["effect_rationale"],
              },
            },
            422,
          ),
      }),
    );
    render(<PowerCalculator language="it" active />);
    fillTwoGroupCase();
    fireEvent.change(textbox(/Perché questo valore/), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Calcola" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Manca la motivazione dell'effetto.");
    expect(alert).toHaveTextContent("Da completare: Motivazione dell'effetto");
  });

  it("warns that the Cohen convention is a weak assumption", () => {
    vi.stubGlobal("fetch", routeFetch());
    render(<PowerCalculator language="it" active />);
    expect(screen.queryByText(/ipotesi debole/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Da dove viene questo valore" }), { target: { value: "COHEN_CONVENTION" } });
    expect(screen.getByText(/La convenzione di Cohen è un'ipotesi debole/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /grande/ }));
    expect(textbox(/^Valore dell'effetto/)).toHaveValue("0,8");
  });

  it("estimates the effect from means and inserts the planning value", async () => {
    const fetchMock = routeFetch();
    vi.stubGlobal("fetch", fetchMock);
    render(<PowerCalculator language="it" active />);
    fireEvent.click(screen.getByRole("button", { name: "Aiutami a stimare l'effetto" }));
    fireEvent.change(textbox("Media gruppo 1"), { target: { value: "10" } });
    fireEvent.change(textbox("SD gruppo 1"), { target: { value: "2,5" } });
    fireEvent.change(textbox("n gruppo 1"), { target: { value: "8" } });
    fireEvent.change(textbox("Media gruppo 2"), { target: { value: "12" } });
    fireEvent.change(textbox("SD gruppo 2"), { target: { value: "2,5" } });
    fireEvent.change(textbox("n gruppo 2"), { target: { value: "8" } });
    fireEvent.click(screen.getByRole("button", { name: "Calcola l'effetto" }));

    expect(await screen.findByText("d di Cohen dalle medie")).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/v1/power/effect-size");
    expect(JSON.parse(String(init?.body))).toEqual({ kind: "d_from_means", mean1: 10, sd1: 2.5, n1: 8, mean2: 12, sd2: 2.5, n2: 8 });
    expect(screen.getByText("d = (m1 - m2) / s_pooled")).toBeInTheDocument();
    expect(screen.getByText("Le stime pubblicate tendono a essere gonfiate.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Inserisci questo valore come effetto" }));
    expect(textbox(/^Valore dell'effetto/)).toHaveValue("0,8");
  });

  it("prepares the justification text with copy and .md/.txt downloads", async () => {
    const fetchMock = routeFetch();
    vi.stubGlobal("fetch", fetchMock);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    render(<PowerCalculator language="it" active />);
    fillTwoGroupCase();
    fireEvent.click(screen.getByRole("button", { name: "Calcola" }));
    await screen.findByRole("region", { name: "Risultato" });

    fireEvent.click(screen.getByRole("button", { name: "Prepara il testo" }));
    expect(await screen.findByText(/Servono 52 topi analizzabili/, { selector: "pre" })).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(([input]) => String(input) === "/v1/power/justification");
    const sent = JSON.parse(String(call?.[1]?.body));
    expect(sent.request).toMatchObject({ family: "T_TWO_SAMPLE", effect: 0.8, dropout: 0.1 });
    expect(sent).not.toHaveProperty("question");

    fireEvent.click(screen.getByRole("radio", { name: "English" }));
    expect(screen.getByText(/52 analysable mice are needed/, { selector: "pre" })).toBeInTheDocument();
    const actions = screen.getByRole("group", { name: "Copia o scarica la giustificazione" });
    fireEvent.click(within(actions).getByRole("button", { name: /Copia il testo/ }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("## Justification\n\n52 analysable mice are needed."));
    fireEvent.click(within(actions).getByRole("button", { name: /\.md$/ }));
    fireEvent.click(within(actions).getByRole("button", { name: /\.txt$/ }));
    expect(URL.createObjectURL).toHaveBeenCalledTimes(2);
  });

  it("renders in English when the interface language is English", async () => {
    vi.stubGlobal("fetch", routeFetch());
    render(<PowerCalculator language="en" active />);
    expect(screen.getByRole("heading", { name: "Power and sample size" })).toBeInTheDocument();
    expect(screen.getByText("Result to be confirmed with a biostatistician; N-Truth does not recommend tests.")).toBeInTheDocument();
    fireEvent.change(textbox(/Experimental unit/), { target: { value: "mouse" } });
    fireEvent.click(within(screen.getByRole("group", { name: /assigned independently/ })).getByRole("radio", { name: "Yes" }));
    fireEvent.change(textbox(/^Effect value/), { target: { value: "0.8" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Where this value comes from" }), { target: { value: "COHEN_CONVENTION" } });
    fireEvent.click(screen.getByRole("button", { name: "Calculate" }));
    const result = await screen.findByRole("region", { name: "Result" });
    expect(within(result).getByText("To enrol (with dropout)")).toBeInTheDocument();
    expect(within(result).getByText(/52 analysable topo/)).toBeInTheDocument();
  });
});
