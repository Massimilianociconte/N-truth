/** Controlla un articolo: upload grezzo, esiti neutri, GRIM solo con dati interi, ARRIVE, lingua. */

import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentForensics } from "../toolsApi";
import { PaperCheck } from "./PaperCheck";

const FORBIDDEN = /errore|frode|conforme|compliant|fraud|\berror\b/i;

function forensics(): DocumentForensics {
  return {
    source: "paper.md",
    parser: "markdown",
    parser_status: "OK",
    options: {},
    counts: {
      statistics_total: 2,
      statistics_by_source: { body: { INCONSISTENT: 1 }, table: { CONSISTENT: 1 } },
      statistics_conclusion_changes: 1,
      descriptives_by_check: {},
      read_warnings: 0,
      arrive: { FOUND: 1, UNCLEAR: 0, NOT_FOUND: 1 },
    },
    statistics: [
      {
        verdict: "INCONSISTENT",
        status: "INCONSISTENT",
        conclusion_changes: true,
        kind: "t",
        statistic: 1.2,
        df1: 18,
        df2: null,
        p_relation: "<",
        p_value: 0.01,
        raw: "t(18) = 1.20, p < .01",
        computed_p: 0.2457,
        computed_range: [0.2389, 0.2526],
        one_tailed_considered: true,
        implied_n: [],
        note: null,
        origin: null,
        origin_note: null,
        location: { source: "body", section: "Results", paragraph: 1 },
      },
      {
        verdict: "CONSISTENT",
        status: "CONSISTENT",
        conclusion_changes: false,
        kind: "F",
        statistic: 5.1,
        df1: 2,
        df2: 27,
        p_relation: "=",
        p_value: 0.013,
        raw: "F(2, 27) = 5.10, p = .013",
        computed_p: 0.0131,
        computed_range: null,
        one_tailed_considered: false,
        implied_n: [],
        note: null,
        origin: null,
        origin_note: null,
        location: { source: "table", table: "table-1", row: 2, column: "p" },
      },
    ],
    descriptives: [
      {
        check: "grim",
        verdict: "INCONSISTENT",
        arithmetic: ["mean 3.47 × n 15 = 52.05"],
        message_it: "La media non è ottenibile da 15 valori interi.",
        message_en: "The mean cannot come from 15 whole values.",
        flags: [],
        details: { mean: "3.47", n: 15, items: 1, decimals: 2 },
        location: { source: "table", table: "table-1", row: 1, label: "Score" },
        excerpt: null,
        context: ["gruppo A"],
      },
      {
        check: "percentage",
        verdict: "CONSISTENT",
        arithmetic: ["12 / 40 = 30.0%"],
        message_it: "La percentuale corrisponde ai conteggi.",
        message_en: "The percentage matches the counts.",
        flags: [],
        details: {},
        location: { source: "body", section: "Results", paragraph: 0 },
        excerpt: "12 of 40 mice (30%)",
        context: [],
      },
    ],
    read_warnings: [],
    parser_warnings: [],
    arrive: {
      kind: "ARRIVE_ESSENTIAL_10_AID",
      disclaimer_it: "Aiuto alla lettura: non stabilisce se l'articolo rispetta le linee guida.",
      disclaimer_en: "Reading aid: it does not establish whether the paper follows the guidelines.",
      reference: "Percie du Sert et al. 2020",
      scientific_validation_status: "not_performed",
      crosswalk_status: "DRAFT",
      compliance_verdict: null,
      counts: { FOUND: 1, UNCLEAR: 0, NOT_FOUND: 1 },
      items: [
        {
          number: 1,
          key: "study_design",
          title_it: "Disegno dello studio",
          title_en: "Study design",
          status: "FOUND",
          aspects_found: ["groups"],
          aspects_missing: [],
          quotes: [{ text: "Mice were allocated to two groups.", section: "Methods" }],
          note_it: "",
          note_en: "",
        },
        {
          number: 4,
          key: "randomisation",
          title_it: "Randomizzazione",
          title_en: "Randomisation",
          status: "NOT_FOUND",
          aspects_found: [],
          aspects_missing: ["method"],
          quotes: [],
          note_it: "Nessuna frase sulla randomizzazione.",
          note_en: "No sentence on randomisation.",
        },
      ],
      conformity_statements: [{ text: "This study followed the ARRIVE guidelines." }],
    },
    wording_policy: null,
    safety_warnings: [],
  };
}

function okResponse() {
  return new Response(
    JSON.stringify({
      document_forensics: forensics(),
      input_mode: "UPLOAD",
      scientific_validation_status: "not_performed",
      wording: "inconsistencies are 'to check', never errors or misconduct",
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );
}

function chooseFile(name = "paper.md", content = "t(18) = 1.20, p < .01") {
  const file = new File([content], name, { type: "text/markdown" });
  fireEvent.change(screen.getByLabelText(/File dell'articolo|Paper file/), { target: { files: [file] } });
  return file;
}

describe("PaperCheck", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("uploads the raw file with options in the query string", async () => {
    const fetchMock = vi.fn(async () => okResponse());
    vi.stubGlobal("fetch", fetchMock);
    render(<PaperCheck language="it" active />);
    const input = screen.getByLabelText(/File dell'articolo/);
    expect(input).toHaveAttribute("accept", ".pdf,.docx,.md,.txt");
    const file = chooseFile();
    fireEvent.click(screen.getByRole("checkbox", { name: /ARRIVE Essential 10/ }));
    fireEvent.change(screen.getByRole("textbox", { name: /n per gruppo/ }), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: "Controlla" }));
    await screen.findByRole("region", { name: "Riepilogo" });

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const parsed = new URL(url, "http://127.0.0.1");
    expect(parsed.pathname).toBe("/v1/forensics/document/upload");
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      filename: "paper.md",
      tables: "true",
      integer_data: "false",
      arrive: "true",
      n_per_group: "10",
    });
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/octet-stream");
    expect(init.body).toBe(file);
  });

  it("classes findings as neutral outcomes with location and arithmetic, never as faults", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okResponse()));
    const { container } = render(<PaperCheck language="it" active />);
    chooseFile();
    fireEvent.click(screen.getByRole("button", { name: "Controlla" }));
    const stats = await screen.findByRole("region", { name: "Statistiche riportate" });

    expect(within(stats).getByRole("heading", { name: "Incoerenza da verificare (1)" })).toBeInTheDocument();
    expect(within(stats).getByRole("heading", { name: "Coerente (1)" })).toBeInTheDocument();
    expect(within(stats).getByText("t(18) = 1.20, p < .01")).toBeInTheDocument();
    expect(within(stats).getByText("Testo · sezione «Results» · paragrafo 2")).toBeInTheDocument();
    expect(within(stats).getByText("Tabella 1 · riga 3 · colonna «p»")).toBeInTheDocument();
    expect(within(stats).getByText("p ricalcolato ≈ 0,2457")).toBeInTheDocument();
    expect(within(stats).getByText(/cambierebbe la conclusione/)).toBeInTheDocument();

    // GRIM non dichiarato: i suoi esiti non compaiono.
    const desc = screen.getByRole("region", { name: "Controlli sui valori descrittivi" });
    expect(within(desc).queryByText("La media non è ottenibile da 15 valori interi.")).not.toBeInTheDocument();
    expect(within(desc).getByText(/Il controllo GRIM non è stato eseguito/)).toBeInTheDocument();
    expect(within(desc).getByText("La percentuale corrisponde ai conteggi.")).toBeInTheDocument();
    expect(within(desc).getByText("12 / 40 = 30.0%")).toBeInTheDocument();

    const arrive = screen.getByRole("region", { name: "Aiuto ARRIVE Essential 10" });
    expect(within(arrive).getByText(/non stabilisce se l'articolo rispetta le linee guida/)).toBeInTheDocument();
    expect(within(arrive).getByText("Trovato")).toBeInTheDocument();
    expect(within(arrive).getByText("Non trovato")).toBeInTheDocument();
    expect(within(arrive).getByText("Mice were allocated to two groups.")).toBeInTheDocument();
    expect(within(arrive).getByText(/citato, non verificato/)).toBeInTheDocument();

    expect(container.textContent ?? "").not.toMatch(FORBIDDEN);
  });

  it("shows GRIM results only when whole-number data were declared", async () => {
    const fetchMock = vi.fn(async () => okResponse());
    vi.stubGlobal("fetch", fetchMock);
    render(<PaperCheck language="it" active />);
    chooseFile();
    fireEvent.click(screen.getByRole("checkbox", { name: /numeri interi/ }));
    fireEvent.click(screen.getByRole("button", { name: "Controlla" }));
    const desc = await screen.findByRole("region", { name: "Controlli sui valori descrittivi" });
    expect(String((fetchMock.mock.calls[0] as unknown as [string])[0])).toContain("integer_data=true");
    expect(within(desc).getByRole("heading", { name: "Medie di dati interi (GRIM) (1)" })).toBeInTheDocument();
    expect(within(desc).getByText("La media non è ottenibile da 15 valori interi.")).toBeInTheDocument();
    expect(within(desc).getByText("mean 3.47 × n 15 = 52.05")).toBeInTheDocument();
    expect(within(desc).getByText("Media controllata: 3.47 · n = 15")).toBeInTheDocument();
    expect(within(desc).getByText("Tabella 1 · riga 2 · Score")).toBeInTheDocument();
    expect(within(desc).getByText(/gruppo A/).closest("details")).not.toBeNull();
  });

  it("explains an unsupported file in plain words", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          // Forma reale (ntruth.forensics.api_routes): solo code + message.
          JSON.stringify({ detail: { code: "forensics_unsupported_format", message: ".odt" } }),
          { status: 422, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    render(<PaperCheck language="it" active />);
    chooseFile("paper.odt");
    fireEvent.click(screen.getByRole("button", { name: "Controlla" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Questo tipo di file non si può controllare. Usa un PDF, un DOCX, un Markdown (.md) o un testo (.txt).");
    expect(within(alert).getByText("forensics_unsupported_format")).toHaveClass("tech-token");
    expect(within(alert).getByText("HTTP 422 · .odt")).toBeInTheDocument();
  });

  it("keeps the engine's Italian-only read message under technical details", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            detail: { code: "forensics_document_unreadable", message: "lettura non riuscita: document.docx: DOCX illeggibile (KeyError)" },
          }),
          { status: 422, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    render(<PaperCheck language="en" active />);
    chooseFile("paper.docx");
    fireEvent.click(screen.getByRole("button", { name: "Check" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The file could not be read.");
    expect(within(alert).getByText(/DOCX illeggibile \(KeyError\)/).closest("details")).not.toBeNull();
  });

  it("asks for a file before calling the engine", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<PaperCheck language="it" active />);
    fireEvent.click(screen.getByRole("button", { name: "Controlla" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Scegli un file da controllare.");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("renders in English with neutral wording", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okResponse()));
    const { container } = render(<PaperCheck language="en" active />);
    expect(screen.getByRole("heading", { name: "Check a paper" })).toBeInTheDocument();
    chooseFile();
    fireEvent.click(screen.getByRole("button", { name: "Check" }));
    const stats = await screen.findByRole("region", { name: "Reported statistics" });
    expect(within(stats).getByRole("heading", { name: "Inconsistency to check (1)" })).toBeInTheDocument();
    expect(within(stats).getByText("Text · section “Results” · paragraph 2")).toBeInTheDocument();
    const desc = screen.getByRole("region", { name: "Checks on descriptive values" });
    expect(within(desc).getByText("Calculation as written by the engine (Italian):")).toBeInTheDocument();
    expect(container.textContent ?? "").not.toMatch(FORBIDDEN);
  });
});
