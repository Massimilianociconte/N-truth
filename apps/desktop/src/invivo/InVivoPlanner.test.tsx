/** Piano in vivo: forma della richiesta, unità dichiarate, CSV, seme intatto, errori e lingua. */

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { saveLastPowerCalculation } from "../power/powerLink";
import type { InVivoPlanResult } from "../toolsApi";
import { csvRows, randomisationCsv } from "./csv";
import { InVivoPlanner } from "./InVivoPlanner";

const BIG_SEED = "9007199254740993"; // 2^53 + 1: JSON.parse lo arrotonderebbe

function planResult(): Omit<InVivoPlanResult, "randomisation"> & { randomisation: Record<string, unknown> } {
  return {
    contract: "NTRUTH_IN_VIVO_PLANNING_AID",
    contract_version: "0.1.0",
    plan_id: "IVP-123",
    template_id: "dam_litter",
    title: "Dieta in gravidanza",
    language: "it",
    declared_units: {
      template_id: "dam_litter",
      status: "DECLARED_NOT_DERIVED",
      status_label_en: "declared, not derived",
      status_label_it: "dichiarata, non derivata",
      allocation_unit: "dam",
      application_unit: "dam",
      exposure_unit: "litter, via the dam",
      measured_on_unit: "pup",
      housing_unit: null,
      nesting_en: "pup within litter within dam",
      nesting_it: "cucciolo nella nidiata nella madre",
      scientific_validation_status: "not_performed",
    },
    sample_sheet_columns: ["animal_id", "dam_id", "litter_id", "factor_level"],
    sample_sheet_csv: "animal_id,dam_id,litter_id,factor_level\nP-001,D-01,L-01,veicolo\nP-002,D-01,L-01,veicolo\nP-003,D-02,L-02,\"dieta, alta\"\n",
    randomisation: {
      list_id: "RL-9",
      seed: "__SEED__",
      seed_source: "secrets.randbits(63)",
      algorithm: "stratified_equal_allocation_shuffle_v1",
      algorithm_description:
        "Equal allocation of dam units to 2 levels; strata: none. Within each stratum, in stratum order, the level labels are shuffled with random.Random(seed).shuffle (one generator for the whole list) and assigned to the allocation units in ID order. Nested units are never allocated individually.",
      rng: "python_random.Random_MT19937",
      python_version: "3.13",
      allocation_unit: "dam",
      blocked_by: [],
      entries: [
        { sequence: 1, allocation_unit_id: "D-01", stratum: "all", cohort_id: null, sex: null, factor_level: "veicolo" },
        { sequence: 2, allocation_unit_id: "D-02", stratum: "all", cohort_id: null, sex: null, factor_level: "dieta, alta" },
      ],
      scientific_validation_status: "not_performed",
    },
    methods_draft: "Le madri sono state assegnate ai gruppi con una lista di randomizzazione.",
    methods_withheld: [],
    power_link: null,
    warnings: [
      {
        code: "too_few_dams_for_subsampling",
        message_it: "Le madri previste sono poche per il piano di sottocampionamento.",
        message_en: "There are few planned dams for the subsampling plan.",
      },
    ],
    derivation_lane_status: "NOT_SUPPORTED_FOR_IN_VIVO_PROFILES",
    derivation_lane_statement_en: "The derivation pipeline does not support in-vivo profiles yet.",
    derivation_lane_statement_it: "La pipeline di derivazione non supporta ancora i profili in vivo.",
    scientific_validation_status: "not_performed",
    strategy: "HANDOFF_ONLY",
    prohibited_outputs: [],
  };
}

/** Risposta grezza come la manda il motore: il seme è un intero JSON oltre 2^53. */
function rawPlanResponse(overrides: Partial<ReturnType<typeof planResult>> = {}): Response {
  const text = JSON.stringify({ ...planResult(), ...overrides }).replace('"__SEED__"', BIG_SEED);
  return new Response(text, { status: 200, headers: { "Content-Type": "application/json" } });
}

const textbox = (name: string | RegExp) => screen.getByRole("textbox", { name });

function fillDamLitter() {
  fireEvent.click(screen.getByRole("radio", { name: /La madre riceve il trattamento/ }));
  fireEvent.change(textbox("Titolo del piano"), { target: { value: "Dieta in gravidanza" } });
  fireEvent.change(textbox("Specie e ceppo (facoltativo)"), { target: { value: "topo C57BL/6J" } });
  fireEvent.change(textbox("Che cosa cambi (fattore)"), { target: { value: "dieta" } });
  fireEvent.change(textbox("Livelli, separati da virgola"), { target: { value: "veicolo; dieta alta" } });
  fireEvent.change(textbox("Che cosa misuri"), { target: { value: "peso" } });
  fireEvent.change(textbox("Quando misuri"), { target: { value: "P21" } });
  fireEvent.change(textbox("Madri per livello"), { target: { value: "6" } });
  fireEvent.change(textbox("Cuccioli misurati per nidiata"), { target: { value: "4" } });
}

describe("InVivoPlanner", () => {
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("offers the three templates and states that units are declared, not derived", () => {
    vi.stubGlobal("fetch", vi.fn());
    render(<InVivoPlanner language="it" active />);
    expect(screen.getByRole("heading", { name: "Piano in vivo" })).toBeInTheDocument();
    for (const name of [
      /Ogni animale riceve il trattamento/,
      /La madre riceve il trattamento, si misurano i cuccioli/,
      /Il trattamento è dato alla gabbia/,
    ]) {
      expect(screen.getByRole("radio", { name })).not.toBeChecked();
    }
    expect(screen.getByText(/non copre ancora gli esperimenti in vivo/)).toBeInTheDocument();
  });

  it("posts the dam/litter request with the exact field names and renders the plan", async () => {
    const fetchMock = vi.fn(async () => rawPlanResponse());
    vi.stubGlobal("fetch", fetchMock);
    render(<InVivoPlanner language="it" active />);
    fillDamLitter();
    // Con le madri il sesso non si usa: le caselle sono disattivate.
    expect(screen.getByRole("checkbox", { name: "Femmine" })).toBeDisabled();
    fireEvent.change(textbox(/Seme della randomizzazione/), { target: { value: "12345678901234567890".slice(0, 19) } });
    fireEvent.click(screen.getByRole("button", { name: "Prepara il piano" }));

    expect(await screen.findByText("Dichiarate da te, non derivate.")).toBeInTheDocument();
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/v1/prospective/in-vivo/plan");
    expect(init.method).toBe("POST");
    const rawBody = String(init.body);
    // Il seme dichiarato viaggia come intero JSON con tutte le cifre.
    expect(rawBody).toContain('"seed":1234567890123456789');
    const body = JSON.parse(rawBody);
    expect(body).toMatchObject({
      template_id: "dam_litter",
      title: "Dieta in gravidanza",
      species_strain: "topo C57BL/6J",
      factor_id: "dieta",
      factor_levels: ["veicolo", "dieta alta"],
      endpoint_id: "peso",
      timepoint_id: "P21",
      allocation_units_per_level: 6,
      pups_per_litter: 4,
      cohort_ids: [],
      sexes: [],
      block_by: [],
      language: "it",
    });
    expect(body).not.toHaveProperty("animals_per_cage");
    expect(body).not.toHaveProperty("power_plan");

    expect(screen.getAllByText("madre", { selector: "dd" })).toHaveLength(2);
    expect(screen.getByText("cucciolo", { selector: "dd" })).toBeInTheDocument();
    // Le unità arrivano come termini inglesi del modello: in italiano si mostrano tradotte.
    expect(screen.getByText("nidiata, tramite la madre", { selector: "dd" })).toBeInTheDocument();
    expect(screen.queryByText("dam", { selector: "dd" })).not.toBeInTheDocument();
    expect(screen.getByText("Le madri previste sono poche per il piano di sottocampionamento.")).toBeInTheDocument();
    expect(screen.getByText("La pipeline di derivazione non supporta ancora i profili in vivo.")).toBeInTheDocument();

    const sheet = screen.getByRole("region", { name: "Sample sheet" });
    expect(within(sheet).getAllByRole("row")).toHaveLength(4);
    expect(within(sheet).getByText("dieta, alta")).toBeInTheDocument();

    // Il seme del motore (oltre 2^53) resta identico, cifra per cifra.
    const random = screen.getByRole("region", { name: "Lista di randomizzazione" });
    expect(within(random).getByText(BIG_SEED)).toHaveClass("tech-token");
    expect(within(random).getByText(/generato dal motore/)).toBeInTheDocument();
    expect(within(random).getByText(/Ogni livello riceve lo stesso numero di unità \(madre\)/)).toBeInTheDocument();
    expect(within(random).getByText(/^Equal allocation of dam units/).closest("details")).not.toBeNull();
    expect(within(random).getAllByRole("cell", { name: "nessuno" })).toHaveLength(2);
    fireEvent.click(within(random).getByRole("button", { name: /\.csv$/ }));
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1);

    const methods = screen.getByRole("region", { name: "Bozza dei Metodi" });
    expect(within(methods).getByRole("button", { name: /Copia la bozza/ })).toBeInTheDocument();
    expect(within(methods).getByRole("button", { name: /\.md$/ })).toBeInTheDocument();
  });

  it("writes a reproducible randomisation CSV with the seed on every row", () => {
    const randomisation = { ...planResult().randomisation, seed: BIG_SEED } as unknown as InVivoPlanResult["randomisation"];
    const rows = csvRows(randomisationCsv(randomisation));
    expect(rows[0]).toEqual(["sequence", "allocation_unit_id", "stratum", "cohort_id", "sex", "factor_level", "seed", "list_id"]);
    expect(rows[2]).toEqual(["2", "D-02", "all", "", "", "dieta, alta", BIG_SEED, "RL-9"]);
  });

  it("shows the engine's plain validation message from a 422 list", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            detail: [
              {
                type: "uneven_cells",
                loc: ["body"],
                msg: "uneven",
                ctx: {
                  message_it: "Le unità non si dividono in parti uguali tra coorti e sessi.",
                  message_en: "The units do not split evenly across cohorts and sexes.",
                },
              },
            ],
          }),
          { status: 422, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    render(<InVivoPlanner language="it" active />);
    fillDamLitter();
    fireEvent.click(screen.getByRole("button", { name: "Prepara il piano" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Le unità non si dividono in parti uguali tra coorti e sessi.");
    expect(within(alert).getByText("uneven_cells")).toHaveClass("tech-token");
  });

  it("links the latest power calculation as a PowerPlanInput when asked", async () => {
    saveLastPowerCalculation({
      request: {
        family: "T_TWO_SAMPLE",
        mode: "A_PRIORI",
        tail: "TWO_SIDED",
        alpha: 0.05,
        power: 0.8,
        allocation_ratio: 1,
        dropout: 0.1,
        multiplicity_m: 1,
        experimental_unit: "madre",
        treatment_assigned_independently: true,
        effect: 0.8,
        effect_source: "DECLARED_SESOI",
        effect_rationale: "Differenza minima rilevante per il fenotipo.",
        language: "it",
      },
      result: {
        family: "T_TWO_SAMPLE",
        required_total_eu: 52,
        required_per_group: [26, 26],
        required_total_with_dropout: 58,
        request_digest: "abcdef0123456789abcdef",
        experimental_unit: "madre",
      },
      savedAt: "2026-12-02T10:00:00Z",
    });
    const fetchMock = vi.fn(async () =>
      rawPlanResponse({
        power_link: {
          kind: "power_plan",
          status: "LINKED",
          candidate_only: true,
          plan_id: "PP-1",
          counted_unit: "madre",
          required_per_group: [26, 26],
          blocked_code: null,
          blocked_message: null,
          result: null,
          strategy: "HANDOFF_ONLY",
          scientific_validation_status: "not_performed",
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<InVivoPlanner language="it" active />);
    fillDamLitter();
    fireEvent.click(screen.getByRole("checkbox", { name: /Collega l'ultimo calcolo di potenza/ }));
    fireEvent.click(screen.getByRole("button", { name: "Prepara il piano" }));
    await screen.findByRole("region", { name: "Calcolo di potenza collegato" });
    const body = JSON.parse(String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body));
    expect(body.power_plan).toEqual({
      query_id: "simple-abcdef0123456789",
      factor_id: "treatment",
      contrast_id: "contrast-abcdef012345",
      endpoint_id: "endpoint-abcdef012345",
      endpoint_type: "CONTINUOUS",
      family: "T_TWO_SAMPLE",
      tail: "TWO_SIDED",
      alpha: 0.05,
      target_power: 0.8,
      allocation_ratio: 1,
      factor_role: "ASSIGNED_INTERVENTION",
      contrast_type: "ASSIGNED_INTERVENTION_EFFECT",
      assignment_event_id: "simple-assign-abcdef0123456789",
      experimental_unit_type: "madre",
      sesoi: {
        source: "DECLARED_SESOI",
        value: 0.8,
        effect_scale: "d",
        endpoint_id: "endpoint-abcdef012345",
        contrast_id: "contrast-abcdef012345",
        rationale: "Differenza minima rilevante per il fenotipo.",
      },
      dropout_rate: 0.1,
      multiplicity_m: 1,
      repeated_measures: false,
      cohen_d: 0.8,
    });
    expect(screen.getByText(/chiede 26 \/ 26 per gruppo, contati come «madre»/)).toBeInTheDocument();
  });

  it("renders in English", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => rawPlanResponse()));
    render(<InVivoPlanner language="en" active />);
    expect(screen.getByRole("heading", { name: "In-vivo plan" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /The dam receives the treatment/ }));
    expect(textbox("Dams per level")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Prepare the plan" }));
    await waitFor(() => expect(screen.getAllByText("Required field.").length).toBeGreaterThan(0));
  });
});
