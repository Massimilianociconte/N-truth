import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { App, ReportBundleV8View } from "./App";
import * as api from "./api";
import canonicalFixture from "./test-fixtures/quick-design-v8-canonical.json";
import type { QuickDesignV8Response, QuickDesignV8Submission } from "./types";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const artifactPreviews = canonicalFixture.response.artifacts;
const profileKnownGaps = canonicalFixture.response.report_bundle.verified_pipeline_contexts[0]
  .conformance_bundle_payload.profile_closure.known_gaps;
function canonicalResponse(): QuickDesignV8Response {
  return {
    planned_design: structuredClone(canonicalFixture.response.planned_design),
    report: structuredClone(canonicalFixture.response.report_bundle),
    artifacts: structuredClone(canonicalFixture.response.artifacts),
    contract: {
      code: "PRD_V8",
      version: "8.0.0",
      strategy_module_status: "HANDOFF_ONLY",
    },
  } as unknown as QuickDesignV8Response;
}
const questions = ["assignment_separability_support", "experimental_unit_instances", "source_diversity", "external_replication"].map(
  (predicateId, index) => ({
    schema_version: "8.0.0",
    question_id: `QUESTION-GUIDED-${index}`,
    predicate_id: predicateId,
    theory_clause_ids: [`DT-${index}`],
    required_predicate_rationales: [`Theory rationale ${index}`],
    known_gap_rationales: index === 0 ? ["Known gap requires review."] : [],
    text: `Theory rationale ${index}`,
    priority_state: "UNREVIEWED",
    priority_review: {
      schema_version: "8.0.0",
      issue_id: "SRR-V8-025",
      status: "SCIENTIFIC_REVIEW_REQUIRED",
      rationale: "Question priority has not received scientific review.",
    },
    evidence_required: {
      schema_version: "8.0.0",
      knowledge_state: "UNKNOWN",
      value: null,
      conflicting_values: [],
      evidence_ids: [],
      source_scope_ids: [],
      rationale: "Evidence request contract is unknown.",
      claim_scope_id: null,
      query_scope_id: "IQ-GUIDED-001",
    },
  }),
);

function builderResponse(action: "PREVIEW" | "CONFIRM", draft: unknown = {}) {
  return {
    schema_version: "8.0.0",
    contract_code: "NTRUTH_QUICK_DESIGN_GUIDED_V8",
    contract_version: "8.0.0",
    action,
    state: action === "PREVIEW" ? "REVIEW_REQUIRED" : "BUILT",
    preview_checksum: "a".repeat(64),
    summary: {
      schema_version: "8.0.0",
      experiment_block_id: "BLOCK-GUIDED-001",
      inferential_query_id: "IQ-GUIDED-001",
      provided_field_ids: ["factor", "factor_levels"],
      unknown_field_ids: ["experimental_unit_instances", "source_diversity"],
      planned_group_count: 2,
      planned_unit_total: 4,
      known_profile_gaps: ["SRR-V8-008"],
      scenario_coverage_status: "NON_EXHAUSTIVE",
      strategy_module_status: "HANDOFF_ONLY",
    },
    visible_questions: questions.slice(0, 3),
    question_queue: questions,
    artifact_previews: artifactPreviews,
    review_snapshot: {
      schema_version: "8.0.0",
      draft,
      conformance_bundle_payload:
        canonicalFixture.response.report_bundle.verified_pipeline_contexts[0]
          .conformance_bundle_payload,
      is_execution_capability: false,
    },
    submission_is_execution_capability: false,
    submission_audit_snapshot:
      action === "PREVIEW"
        ? {
            schema_version: "8.0.0",
            knowledge_state: "UNKNOWN",
            value: null,
            conflicting_values: [],
            evidence_ids: [],
            source_scope_ids: [],
            rationale: "Exact preview review is required.",
            claim_scope_id: null,
            query_scope_id: "IQ-GUIDED-001",
          }
        : {
            schema_version: "8.0.0",
            knowledge_state: "PRESENT",
            value: canonicalFixture.submission,
            conflicting_values: [],
            evidence_ids: ["EV-GUIDED-001"],
            source_scope_ids: [],
            rationale: null,
            claim_scope_id: null,
            query_scope_id: "IQ-GUIDED-001",
          },
    canonical_result:
      action === "PREVIEW"
        ? {
            schema_version: "8.0.0",
            knowledge_state: "UNKNOWN",
            value: null,
            conflicting_values: [],
            evidence_ids: [],
            source_scope_ids: [],
            rationale: "PREVIEW does not execute the canonical lane.",
            claim_scope_id: null,
            query_scope_id: "IQ-GUIDED-001",
          }
        : {
            schema_version: "8.0.0",
            knowledge_state: "PRESENT",
            value: canonicalFixture.response,
            conflicting_values: [],
            evidence_ids: ["EV-GUIDED-001"],
            source_scope_ids: [],
            rationale: null,
            claim_scope_id: null,
            query_scope_id: "IQ-GUIDED-001",
          },
    confirmed_snapshot_checksum:
      action === "PREVIEW"
        ? {
            schema_version: "8.0.0",
            knowledge_state: "UNKNOWN",
            value: null,
            conflicting_values: [],
            evidence_ids: [],
            source_scope_ids: [],
            rationale: "Checksum exists only after CONFIRM.",
            claim_scope_id: null,
            query_scope_id: "IQ-GUIDED-001",
          }
        : {
            schema_version: "8.0.0",
            knowledge_state: "PRESENT",
            value: "b".repeat(64),
            conflicting_values: [],
            evidence_ids: ["EV-GUIDED-001"],
            source_scope_ids: [],
            rationale: null,
            claim_scope_id: null,
            query_scope_id: "IQ-GUIDED-001",
          },
  };
}

function pythonJson(value: unknown): string {
  if (value === null || typeof value === "boolean" || typeof value === "number") {
    return JSON.stringify(value);
  }
  if (typeof value === "string") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(pythonJson).join(", ")}]`;
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .map((key) => `${JSON.stringify(key)}: ${pythonJson(record[key])}`)
      .join(", ")}}`;
  }
  throw new Error("not JSON serializable");
}

async function sha256Hex(value: unknown): Promise<string> {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(pythonJson(value)),
  );
  return Array.from(
    new Uint8Array(digest),
    (byte) => byte.toString(16).padStart(2, "0"),
  ).join("");
}

async function stableId(prefix: string, ...parts: string[]): Promise<string> {
  const digest = await sha256Hex(parts);
  return `${prefix}-${digest.slice(0, 12)}`;
}

async function sealBuilderResponse(
  response: Record<string, unknown>,
  draft: Record<string, unknown>,
): Promise<void> {
  const summary = response.summary as Record<string, unknown>;
  const groups = draft.planned_groups as Array<Record<string, unknown>>;
  const blockId = await stableId(
    "BLOCK-QD",
    String(draft.template_id),
    String(draft.block_title),
  );
  summary.experiment_block_id = blockId;
  summary.inferential_query_id = await stableId(
    "IQ-QD",
    blockId,
    String(draft.factor_id),
    String(draft.contrast_id),
    String(draft.endpoint_id),
    String(draft.timepoint_id),
    String(draft.estimand),
    String(draft.population_scope),
    String(draft.inference_level),
  );
  summary.planned_group_count = groups.length;
  summary.planned_unit_total = groups.reduce(
    (total, group) => total + Number(group.planned_count),
    0,
  );
  const snapshot = response.review_snapshot as Record<string, unknown>;
  const bundle = snapshot.conformance_bundle_payload as Record<string, unknown>;
  const profile = bundle.profile_closure as Record<string, unknown>;
  const theory = bundle.theory as Record<string, unknown>;
  summary.known_profile_gaps = structuredClone(profile.known_gaps);
  const artifacts = response.artifact_previews as Array<Record<string, unknown>>;
  response.preview_checksum = await sha256Hex({
    draft: snapshot.draft,
    theory_checksum: theory.declared_checksum,
    questions: response.question_queue,
    artifacts: artifacts.map((artifact) => artifact.content_checksum),
    summary,
  });
  if (response.action === "CONFIRM") {
    const submission = response.submission_audit_snapshot as Record<string, unknown>;
    const result = response.canonical_result as Record<string, unknown>;
    const confirmed = response.confirmed_snapshot_checksum as Record<string, unknown>;
    confirmed.value = await sha256Hex({
      preview_checksum: response.preview_checksum,
      submission_audit_snapshot: submission.value,
      canonical_result: result.value,
    });
  }
}

function change(label: string, value: string): void {
  fireEvent.change(screen.getByRole("textbox", { name: label }), {
    target: { value },
  });
}

async function completeGuidedFlow(fetchMock: ReturnType<typeof vi.fn>): Promise<void> {
  render(<App />);
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  fireEvent.click(screen.getByRole("button", { name: "Importa fonti" }));

  expect(screen.queryByRole("textbox", { name: /QuickDesignV8Submission JSON/i })).not.toBeInTheDocument();
  expect(screen.getByText("Passo 1 di 5")).toBeInTheDocument();
  change("Titolo dell’esperimento", "Dose response in cultured cells");
  fireEvent.click(screen.getByRole("button", { name: "Continua" }));

  change("Origine del materiale biologico", "Primary fibroblast cultures");
  change("Come è stato preparato", "One culture preparation per donor");
  change("Unità di origine", "culture_preparation");
  change("Unità sperimentale candidata", "well");
  fireEvent.click(screen.getByRole("button", { name: "Continua" }));

  change("Fattore", "treatment");
  change("Livelli del fattore", "vehicle, drug");
  change("Confronto principale", "vehicle_vs_drug");
  change("Endpoint", "viability");
  change("Timepoint", "T24H");
  change("Effetto da stimare (estimand)", "mean_difference");
  change("A chi si applica il risultato", "cultures_under_protocol_x");
  change("Livello a cui trai la conclusione", "culture");
  fireEvent.click(screen.getByRole("button", { name: "Continua" }));

  change("Unità a cui assegni il trattamento", "well");
  change("Codici delle unità assegnate", "assign-well-01, assign-well-02");
  change("Unità su cui applichi il trattamento", "well");
  change("Codici delle unità trattate", "application-well-a, application-well-b");
  change("Intervento", "drug-batch-2026-08");
  change("Unità realmente esposta al trattamento", "plate");
  change("Codici delle unità esposte", "plate-01");
  change("Come arriva il trattamento", "direct_medium_addition");
  change("Contenitore durante l’esposizione", "plate-01");
  change("Spiega la risposta sull’influenza tra unità", "A shared plate environment could connect wells.");
  fireEvent.change(screen.getByRole("combobox", { name: "Le unità possono influenzarsi a vicenda?" }), {
    target: { value: "POSSIBLE" },
  });
  fireEvent.change(screen.getByRole("combobox", { name: "Quando assegni il trattamento rispetto a quando lo applichi?" }), {
    target: { value: "BEFORE" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Continua" }));

  change("Unità che conti nel piano", "well");
  change("Gruppo 1", "vehicle");
  change("Coorte del gruppo 1", "cohort-vehicle");
  change("Livello del fattore nel gruppo 1", "vehicle");
  fireEvent.change(screen.getByRole("spinbutton", { name: "Unità nel gruppo 1" }), {
    target: { value: "2" },
  });
  change("Gruppo 2", "drug");
  change("Coorte del gruppo 2", "cohort-drug");
  change("Livello del fattore nel gruppo 2", "drug");
  fireEvent.change(screen.getByRole("spinbutton", { name: "Unità nel gruppo 2" }), {
    target: { value: "2" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Mostra l’anteprima da controllare" }));

  expect(await screen.findByText("NON_EXHAUSTIVE")).toBeInTheDocument();
  expect(screen.getByTestId("preview-authority")).toHaveTextContent("non è il risultato finale e non approva il disegno");
  expect(screen.getByText("factor · factor_levels")).toBeInTheDocument();
  expect(
    screen.getByText("experimental_unit_instances · source_diversity"),
  ).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Unità che conti nel piano" })).toBeDisabled();
  expect(screen.getByRole("textbox", { name: "Gruppo 1" })).toBeDisabled();
  expect(screen.getByRole("textbox", { name: "Coorte del gruppo 1" })).toBeDisabled();
  expect(screen.getByRole("spinbutton", { name: "Unità nel gruppo 1" })).toBeDisabled();
  expect(screen.getAllByRole("radio", { name: /Theory rationale/ })).toHaveLength(3);
  expect(screen.getAllByText(/UNREVIEWED/)).toHaveLength(3);
  expect(screen.getByText(profileKnownGaps.join(" · "))).toBeInTheDocument();
  expect(screen.getByText("Tutte le domande (4)")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: /Scarica/ })).toHaveLength(3);
  fireEvent.click(screen.getAllByRole("radio", { name: /Theory rationale/ })[0]);
  change("Il tuo ruolo", "researcher");
  fireEvent.click(screen.getByRole("checkbox", { name: "Ho controllato questa anteprima così com’è" }));
  fireEvent.click(screen.getByRole("button", { name: "Conferma e calcola il risultato" }));
}

describe("PRD v8 guided desktop flow", () => {
  it("consumes the atomic CONFIRM result without a second canonical POST", async () => {
    let reviewedPreviewChecksum = "";
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/v1/health")) return jsonResponse({ status: "ok", version: "test" });
      if (url === "/v8/quick-design/build-submission") {
        const request = JSON.parse(String(init?.body));
        const response = builderResponse(request.action, request.draft) as Record<string, unknown>;
        await sealBuilderResponse(response, request.draft);
        if (request.action === "PREVIEW") {
          reviewedPreviewChecksum = String(response.preview_checksum);
        }
        return jsonResponse(response);
      }
      throw new Error(`unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    await completeGuidedFlow(fetchMock);

    expect(await screen.findByRole("heading", { name: "Risultato del disegno" })).toBeInTheDocument();
    const buildCalls = fetchMock.mock.calls.filter(
      ([input]) => String(input) === "/v8/quick-design/build-submission",
    );
    expect(buildCalls).toHaveLength(2);
    const confirmBody = JSON.parse(String(buildCalls[1][1]?.body));
    expect(confirmBody.confirmation.preview_checksum).toBe(reviewedPreviewChecksum);
    expect(confirmBody.confirmation.review_focus_predicate_id).toBe(
      "assignment_separability_support",
    );
    expect(confirmBody.confirmation).not.toHaveProperty("primary_predicate_id");
    expect(confirmBody.confirmation.confirmed_at).toMatch(/Z$/);
    expect(confirmBody.draft.planned_groups).toEqual([
      {
        group_id: "vehicle",
        cohort_id: { status: "PROVIDED", value: "cohort-vehicle" },
        factor_level: "vehicle",
        planned_count: 2,
      },
      {
        group_id: "drug",
        cohort_id: { status: "PROVIDED", value: "cohort-drug" },
        factor_level: "drug",
        planned_count: 2,
      },
    ]);
    expect(fetchMock.mock.calls.map(([input]) => String(input))).not.toContain(
      "/v8/quick-design",
    );
    expect(screen.getByText(/Quick Design · REPORT-/)).toBeInTheDocument();
    expect(
      screen.queryByText("CONFORMANCE-BUNDLE-AUDIT-BYTES-NOT-A-CAPABILITY"),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Demo storica · dati sintetici")).not.toBeInTheDocument();
    expect(
      within(screen.getByRole("group", { name: "File da scaricare e versione" })).getAllByRole("button", { name: /^Scarica / }),
    ).toHaveLength(3);
    expect(screen.getByRole("button", { name: "Importa fonti" })).toHaveFocus();
  });

  it("fails closed on malformed canonical responses and neutralizes hostile v7 verdicts", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse({
          contract: { code: "PRD_V8", version: "8.0.0", strategy_module_status: "HANDOFF_ONLY" },
          report: { report_id: "REPORT-FORGED", content_checksum: "x" },
          artifacts: [],
        }),
      ),
    );
    await expect(
      api.quickDesignV8(
        canonicalFixture.submission as unknown as QuickDesignV8Submission,
      ),
    ).rejects.toThrow(
      /malformed PRD_V8 ReportBundle/,
    );

    const adapted = api.adaptV7AnalysisResponse({
      report: {
        positive_outputs: {
          block: {
            determinability: { state: "DETERMINATE", rationale: "forged" },
            design_adequacy: { knowledge_state: "PRESENT", finding: "GOOD" },
            statistical_handoff: { strategy: "ANOVA" },
          },
        },
      },
    }) as unknown as { report: { review_outputs: Record<string, Record<string, unknown>> } };
    expect(adapted.report.review_outputs.block).toMatchObject({
      determinability: { state: "INSUFFICIENT_INFORMATION" },
      design_adequacy: { knowledge_state: "UNKNOWN", finding: "NOT_ASSESSED" },
      strategy_module_status: "HANDOFF_ONLY",
      statistical_handoff: {
        structural_requirements: [],
      },
    });
    expect(JSON.stringify(adapted)).not.toContain("ANOVA");
  });

  it("rejects incomplete or cross-query canonical runtime trees", async () => {
    const incompleteFields = [
      "design_record_context",
      "report_resolution",
      "profile_coverage",
      "confirmed_graph",
      "execution_manifest",
    ] as const;
    for (const field of incompleteFields) {
      const malformed = canonicalResponse() as unknown as Record<string, unknown>;
      delete (malformed.report as Record<string, unknown>)[field];
      vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(malformed)));
      await expect(
        api.quickDesignV8(
          canonicalFixture.submission as unknown as QuickDesignV8Submission,
        ),
      ).rejects.toThrow(/malformed PRD_V8 ReportBundle/);
    }

    const crossQuery = canonicalResponse();
    crossQuery.report.query_sections[0].claim_set.inferential_query_id = "IQ-FORGED";
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(crossQuery)));
    await expect(
      api.quickDesignV8(
        canonicalFixture.submission as unknown as QuickDesignV8Submission,
      ),
    ).rejects.toThrow(/malformed PRD_V8 ReportBundle/);
  });

  it("rejects a guided summary that cannot be rendered safely", async () => {
    const malformed = builderResponse("PREVIEW", {}) as unknown as {
      summary: Record<string, unknown>;
    };
    malformed.summary.provided_field_ids = "forged-not-an-array";
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(malformed)));

    await expect(
      api.buildQuickDesignSubmission({
        action: "PREVIEW",
        draft: {} as never,
      }),
    ).rejects.toThrow(/malformed PRD v8 build response/);
  });

  it("requires a non-executable review snapshot bound to the submitted draft", async () => {
    const draft = { fixture_draft: "exact-reviewed-bytes" };
    const missing = builderResponse("PREVIEW", draft) as Record<string, unknown>;
    delete missing.review_snapshot;
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(missing)));
    await expect(
      api.buildQuickDesignSubmission({ action: "PREVIEW", draft: draft as never }),
    ).rejects.toThrow(/malformed PRD v8 build response/);

    const mismatched = builderResponse("PREVIEW", { fixture_draft: "forged" });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(mismatched)));
    await expect(
      api.buildQuickDesignSubmission({ action: "PREVIEW", draft: draft as never }),
    ).rejects.toThrow(/malformed PRD v8 build response/);

    const forgedVersion = builderResponse("PREVIEW", {
      schema_version: "7.0.0",
      ...draft,
    });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(forgedVersion)));
    await expect(
      api.buildQuickDesignSubmission({ action: "PREVIEW", draft: draft as never }),
    ).rejects.toThrow(/malformed PRD v8 build response/);
  });

  it("renders query-section lineage, evidence content and PRESENT review records", () => {
    const rich = canonicalResponse();
    const section = rich.report.query_sections[0];
    const claim = section.claim_set.claims[0];
    claim.claim_id = "CLAIM-QUERY-SECTION-SENTINEL";
    claim.required_predicates = ["required-predicate-sentinel"];
    claim.irrelevant_predicates = [
      { id: "irrelevant-predicate-sentinel", rationale: "irrelevant rationale sentinel" },
    ];
    claim.assumptions = ["assumption-sentinel"];
    claim.proof_trace[0].step_id = "proof-step-sentinel";
    claim.proof_trace[0].predicate_references = [
      {
        predicate_id: "predicate-reference-sentinel",
        predicate_value: {
          schema_version: "8.0.0",
          knowledge_state: "PRESENT",
          value: "predicate-value-sentinel",
          conflicting_values: [],
          evidence_ids: ["EV-PREDICATE-SENTINEL"],
          source_scope_ids: [],
          rationale: null,
          claim_scope_id: null,
          query_scope_id: section.inferential_query.id,
        },
      },
    ];
    claim.proof_trace[0].input_record_references = [
      { record_id: "input-record-sentinel" },
    ];
    rich.report.source_records[0].source_version = "source-version-sentinel";
    rich.report.evidence_records[0].locator = "locator-sentinel";
    rich.report.evidence_records[0].original_text = "original-evidence-text-sentinel";
    for (const [field, value] of [
      ["human_confirmations", "confirmation-record-sentinel"],
      ["conflicts", "conflict-record-sentinel"],
      ["sensitivities", "sensitivity-record-sentinel"],
    ] as const) {
      const state = {
        schema_version: "8.0.0" as const,
        knowledge_state: "PRESENT" as const,
        value: [{ record: value }],
        conflicting_values: [],
        evidence_ids: ["EV-REVIEW-SENTINEL"],
        source_scope_ids: [],
        rationale: null,
        claim_scope_id: null,
        query_scope_id: section.inferential_query.id,
      };
      rich.report[field] = state;
      section[field] = state;
    }

    render(<ReportBundleV8View result={rich} language="it" />);

    for (const sentinel of [
      "CLAIM-QUERY-SECTION-SENTINEL",
      "required-predicate-sentinel",
      "irrelevant-predicate-sentinel",
      "irrelevant rationale sentinel",
      "assumption-sentinel",
      "proof-step-sentinel",
      "predicate-reference-sentinel",
      "predicate-value-sentinel",
      "EV-PREDICATE-SENTINEL",
      "input-record-sentinel",
      "source-version-sentinel",
      "locator-sentinel",
      "original-evidence-text-sentinel",
      "confirmation-record-sentinel",
      "conflict-record-sentinel",
      "sensitivity-record-sentinel",
    ]) {
      expect(screen.getAllByText(new RegExp(sentinel)).length).toBeGreaterThan(0);
    }
  });

  it("closes on Escape, traps focus and restores the import trigger", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ status: "ok", version: "test" })),
    );
    render(<App />);
    const trigger = screen.getByRole("button", { name: "Importa fonti" });
    fireEvent.click(trigger);
    const dialog = await screen.findByRole("dialog");
    const close = within(dialog).getByRole("button", { name: "Chiudi" });
    close.focus();
    fireEvent.keyDown(dialog, { key: "Tab", shiftKey: true });
    expect(document.activeElement).not.toBe(document.body);
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
  });
});
