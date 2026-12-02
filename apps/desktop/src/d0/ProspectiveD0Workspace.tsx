import {
  AlertTriangle,
  Check,
  ChevronRight,
  ClipboardList,
  FileText,
  FlaskConical,
  Link2,
  Plus,
  Table2,
  Trash2,
} from "lucide-react";
import { useLayoutEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  compileProspectiveD0,
  D0_PREVIEW_RULE,
  D0_RULESET_ID,
  D0_RULESET_VERSION,
  type ProspectiveD0CompilePayload,
  type ProspectiveD0CompileResponse,
} from "../api";
import { PlanExecutionPanel } from "./PlanExecutionPanel";
import { PseudoreplicationRiskCard } from "./PseudoreplicationRiskCard";
import { countUniqueAllocationUnits, createSampleRow, D0RowIdentity, sampleSheetLocator } from "./rowHelpers";
import { canonicalIssues, draftTarget, fieldId, validateD0, type D0FieldTarget, type D0ValidationIssue } from "./validation";
import { ValidationSummary } from "./ValidationSummary";
import { PlainTyped, TechnicalDetails, TechToken, TYPED_STATE_LABEL } from "../plainLanguage";
import type {
  D0DesignDraft,
  D0Evidence,
  D0Language,
  DeterminabilityState,
  LifecycleCount,
  LifecycleStatus,
  ProofPremise,
  SampleSheetRow,
} from "./types";

const STEPS = ["scope", "profile", "samples", "review"] as const;
type Step = (typeof STEPS)[number];

const INITIAL_DRAFT: D0DesignDraft = {
  question: "Il trattamento modifica la vitalità cellulare a 24 ore?",
  inferenceTarget: "Pozzetti della piastra P01 nella coltura CULT-001",
  factorName: "Trattamento",
  factorKind: "treatment",
  levelA: "Controllo veicolo",
  levelB: "Composto 10 µM",
  endpointName: "Vitalità cellulare a 24 ore",
  endpointId: "EP-VIABILITY-24H",
  measuredOn: "Well",
  allocationLevel: "Well",
  applicationLevel: "Well",
  independentlyAssigned: "UNKNOWN",
  independenceMechanism: "",
  sharedEnvironment: "Piastra P01, incubatore e giornata di acquisizione",
  targetBiologicalUnit: "Well",
  effectMeasure: "Differenza tra medie",
  estimandTargetPopulation: "Pozzetti dichiarati nel blocco D0",
  generalizationLevel: "Condizioni di coltura e trattamento dichiarate",
  estimandCondition: "",
  reviewerRole: "researcher",
};

const INITIAL_ROWS: SampleSheetRow[] = [
  ["D0-CTL-001", "SRC-001", "PREP-001", "CULT-001", "P01", "A01", "Controllo veicolo"],
  ["D0-CTL-002", "SRC-001", "PREP-001", "CULT-001", "P01", "A02", "Controllo veicolo"],
  ["D0-TRT-001", "SRC-001", "PREP-001", "CULT-001", "P01", "A03", "Composto 10 µM"],
  ["D0-TRT-002", "SRC-001", "PREP-001", "CULT-001", "P01", "A04", "Composto 10 µM"],
].map(([sampleId, sourceId, preparationId, cultureId, plateId, wellId, factorLevel]) => ({
  sampleId,
  sourceId,
  preparationId,
  cultureId,
  plateId,
  wellId,
  factorLevel,
  batchId: "BATCH-001",
  dayId: "DAY-001",
  operatorId: "",
  incubatorId: "INC-001",
  timepoint: "24 h",
  endpointId: "EP-VIABILITY-24H",
  lifecycleStatus: "planned",
  exclusionReason: "",
  fileRef: "",
}));

const SAMPLE_SCHEMA = [
  ["sample_id", "string", "required", "univoco"],
  ["source_id", "string/null", "required header", "cella vuota = null; non usare segnaposto"],
  ["preparation_id", "string/null", "required header", "cella vuota = null; non usare segnaposto"],
  ["culture_id", "string/null", "optional", "coltura"],
  ["plate_id", "string/null", "optional", "contenimento fisico; richiesto dal template D0"],
  ["well_id", "string/null", "optional", "coordinate normalizzate; richiesto dal template D0"],
  ["factor_level_*", "categorical", "required per factor", "una colonna per fattore"],
  ["batch_id", "string/null", "optional", "rende il batch osservabile, non prova confondimento"],
  ["day_id", "string/null", "optional", "giornata operativa per il controllo del confondimento"],
  ["operator_id", "string/null", "optional", "operatore pseudonimizzato; non inserire nomi"],
  ["incubator_id", "string/null", "optional", "ambiente condiviso per livello del fattore"],
  ["timepoint", "typed", "optional", "unità temporale esplicita"],
  ["endpoint_id", "string", "optional", "per rappresentazione long form"],
  ["lifecycle_status", "enum", "required", "planned, treated, observed, excluded, analysed"],
  ["exclusion_reason", "string/null", "conditional", "fase, criterio e autore quando excluded"],
  ["file_ref", "string/null", "optional", "hash o URI locale"],
] as const;

const STATE_COPY: Array<{
  state: DeterminabilityState;
  conditionIt: string;
  conditionEn: string;
  outputIt: string;
  outputEn: string;
  singleN: "yes" | "branch" | "no";
}> = [
  {
    state: "DETERMINATE",
    conditionIt: "Le informazioni decisive sono complete e coerenti",
    conditionEn: "The decisive information is complete and consistent",
    outputIt: "Unità sperimentale, n e spiegazione passo per passo",
    outputEn: "Experimental unit, n and a step-by-step explanation",
    singleN: "yes",
  },
  {
    state: "CONDITIONALLY_DETERMINATE",
    conditionIt: "Restano scenari possibili, non ancora confermati",
    conditionEn: "Possible scenarios remain, not yet confirmed",
    outputIt: "Esiti alternativi «se… allora» e la domanda che li distingue",
    outputEn: "Alternative “if… then” outcomes and the question that decides between them",
    singleN: "branch",
  },
  {
    state: "MULTIPLE_PLAUSIBLE_GRAPHS",
    conditionIt: "Più strutture dell’esperimento sono compatibili con i dati",
    conditionEn: "More than one experiment structure fits the data",
    outputIt: "Alternative, conseguenze e la domanda che le distingue",
    outputEn: "Alternatives, consequences and the question that tells them apart",
    singleN: "no",
  },
  {
    state: "INSUFFICIENT_INFORMATION",
    conditionIt: "Mancano informazioni decisive e non si possono dedurre",
    conditionEn: "Decisive information is missing and cannot be inferred",
    outputIt: "Nessun n: cosa manca e la domanda più semplice da porre",
    outputEn: "No n: what is missing and the simplest question to ask",
    singleN: "no",
  },
  {
    state: "CONFLICTING_INFORMATION",
    conditionIt: "Le fonti si contraddicono",
    conditionEn: "The sources contradict each other",
    outputIt: "Il contrasto resta visibile e il calcolo si ferma",
    outputEn: "The conflict stays visible and the computation stops",
    singleN: "no",
  },
  {
    state: "INVALID_GRAPH",
    conditionIt: "I dati violano regole di struttura (es. codici duplicati)",
    conditionEn: "The data break structural rules (e.g. duplicate IDs)",
    outputIt: "Errori da correggere",
    outputEn: "Errors to fix",
    singleN: "no",
  },
  {
    state: "OUT_OF_SCOPE",
    conditionIt: "Il disegno non rientra in questo modello",
    conditionEn: "The design does not fit this template",
    outputIt: "Solo un riepilogo della struttura",
    outputEn: "A structure summary only",
    singleN: "no",
  },
];

/** Colonne della sample sheet: nome semplice sopra la chiave del formato file. */
const SAMPLE_COLUMNS: Array<[string, string, string, string]> = [
  ["Campione", "Sample", "sample_id", " *"],
  ["Origine", "Source", "source_id", " *"],
  ["Preparazione", "Preparation", "preparation_id", " *"],
  ["Coltura", "Culture", "culture_id", ""],
  ["Piastra", "Plate", "plate_id", " *"],
  ["Pozzetto", "Well", "well_id", " *"],
  ["Livello", "Level", "factor_level", " *"],
  ["Lotto", "Batch", "batch_id", ""],
  ["Giorno", "Day", "day_id", ""],
  ["Operatore", "Operator", "operator_id", ""],
  ["Incubatore", "Incubator", "incubator_id", ""],
  ["Timepoint", "Timepoint", "timepoint", ""],
  ["Endpoint", "Endpoint", "endpoint_id", " *"],
  ["Stato", "Status", "lifecycle_status", " *"],
  ["Motivo esclusione", "Exclusion reason", "exclusion_reason", ""],
  ["File", "File", "file_ref", ""],
];

const PHASE_LABEL: Record<string, { it: string; en: string }> = {
  planned_n: { it: "Pianificati", en: "Planned" },
  allocated_n: { it: "Assegnati", en: "Allocated" },
  treated_n: { it: "Trattati", en: "Treated" },
  observed_n: { it: "Osservati", en: "Observed" },
  excluded_n: { it: "Esclusi", en: "Excluded" },
  analysed_n: { it: "Analizzati", en: "Analysed" },
};

const LEVEL_LABEL: Record<string, { it: string; en: string }> = {
  Well: { it: "Pozzetto", en: "Well" },
  Plate: { it: "Piastra", en: "Plate" },
  UNKNOWN: { it: "Non noto", en: "Unknown" },
  TRUE: { it: "Sì", en: "Yes" },
  FALSE: { it: "No", en: "No" },
};

const LIFECYCLE_STATUSES: LifecycleStatus[] = [
  "planned",
  "treated",
  "observed",
  "excluded",
  "analysed",
];

function text(language: D0Language, it: string, en: string): string {
  return language === "it" ? it : en;
}

function factorId(name: string): string {
  const normalized = name
    .normalize("NFKD")
    .replace(/[^a-zA-Z0-9]+/g, "_")
    .replace(/^_|_$/g, "")
    .toLocaleLowerCase();
  return normalized || "primary";
}

function nullIfBlank(value: string): string | null {
  const normalized = value.trim();
  return normalized || null;
}

function exclusionPhase(reason: string): ProspectiveD0CompilePayload["rows"][number]["exclusionPhase"] {
  const normalized = reason.toLocaleLowerCase().replaceAll("-", "_");
  for (const phase of [
    "pre_allocation",
    "post_allocation",
    "post_treatment",
    "post_measurement",
    "post_outcome",
  ] as const) {
    if (normalized.includes(phase)) return phase;
  }
  return reason.trim() ? "unknown" : null;
}

function exclusionAuthorRole(reason: string): string | null {
  const match = reason.match(/(?:autore|author)\s*:\s*([^|]+)/i);
  return match ? nullIfBlank(match[1]) : null;
}

function createExperimentBlockId(): string {
  if (typeof globalThis.crypto.randomUUID === "function") {
    return `EB-D0-${globalThis.crypto.randomUUID()}`;
  }
  const words = new Uint32Array(4);
  globalThis.crypto.getRandomValues(words);
  return `EB-D0-${Array.from(words, (word) => word.toString(16).padStart(8, "0")).join("")}`;
}

function canonicalEvidenceLocator(evidence: { file_id: string; page?: number | null; section_title?: string | null; cell?: { sheet?: string | null; table_id: string; row: number; column: string } | null }): string {
  if (evidence.cell) {
    const sheet = evidence.cell.sheet ? `${evidence.cell.sheet}!` : "";
    return `${evidence.file_id} · ${sheet}${evidence.cell.column}${evidence.cell.row}`;
  }
  if (evidence.page != null) return `${evidence.file_id} · page ${evidence.page}`;
  if (evidence.section_title) return `${evidence.file_id} · ${evidence.section_title}`;
  return evidence.file_id;
}

function lifecycleCounts(
  rows: SampleSheetRow[],
  draft: D0DesignDraft,
): LifecycleCount[] {
  const groups = [draft.levelA, draft.levelB];
  const phases: LifecycleCount["phase"][] = [
    "planned_n",
    "allocated_n",
    "treated_n",
    "observed_n",
    "excluded_n",
    "analysed_n",
  ];

  return groups.flatMap((group) =>
    phases.map((phase) => {
      const isPlanned = phase === "planned_n";
      // Appendix O registra uno stato corrente per riga, non una storia degli
      // eventi. Da quel solo campo non e lecito ricostruire conteggi cumulativi
      // treated/observed/excluded/analysed. Il backend canonico potra emetterli
      // soltanto quando esiste un lifecycle/event ledger auditabile.
      const reportable = isPlanned && draft.allocationLevel !== "UNKNOWN";
      return {
        phase,
        group,
        value: reportable
          ? isPlanned
            ? countUniqueAllocationUnits(rows, group, draft.allocationLevel)
            : null
          : null,
        quantifier: reportable ? "EXACT" : "NOT_REPORTED",
        unitType: draft.allocationLevel,
        factorId: factorId(draft.factorName),
        contrastId: `${factorId(draft.factorName)}:${draft.levelA}_vs_${draft.levelB}`,
        endpointId: draft.endpointId,
        timepoint: rows[0]?.timepoint || "UNKNOWN",
        evidenceId: "d0-evidence-samplesheet",
        sourceCell: sampleSheetLocator(rows.length),
        source: phase === "allocated_n" ? "derived" : "SampleSheet",
      };
    }),
  );
}

export function ProspectiveD0Workspace({
  active,
  language,
}: {
  active: boolean;
  language: D0Language;
}) {
  const [step, setStep] = useState<Step>("scope");
  const [draft, setDraft] = useState<D0DesignDraft>(INITIAL_DRAFT);
  const [rows, setRows] = useState<SampleSheetRow[]>(INITIAL_ROWS);
  const [experimentBlockId] = useState(createExperimentBlockId);
  const [compileResult, setCompileResult] = useState<ProspectiveD0CompileResponse | null>(null);
  const [compileError, setCompileError] = useState<{ message: string; technical?: string } | null>(null);
  const [compiling, setCompiling] = useState(false);
  const compileGeneration = useRef(0);
  const [selectedEvidenceId, setSelectedEvidenceId] = useState("d0-evidence-factor");
  const [selectedCanonicalEvidenceId, setSelectedCanonicalEvidenceId] = useState<string | null>(null);
  const [rowIdentity] = useState(() => new D0RowIdentity());
  const [compileIssues, setCompileIssues] = useState<D0ValidationIssue[]>([]);
  const [focusTarget, setFocusTarget] = useState<D0FieldTarget | null>(null);

  useLayoutEffect(() => {
    if (focusTarget) document.getElementById(fieldId(focusTarget))?.focus();
  }, [focusTarget]);

  const navigateToField = (target: D0FieldTarget) => {
    setStep(target.step);
    setFocusTarget({ ...target });
  };

  const currentStep = STEPS.indexOf(step);
  const dynamicFactorColumn = `factor_level_${factorId(draft.factorName)}`;

  const localIssues = useMemo(() => validateD0(draft, rows, language), [draft, rows, language]);
  const missingFacts = localIssues.filter((issue) => issue.category === "required");
  const invariantErrors = localIssues.filter((issue) => issue.category === "invariant");
  const capabilityErrors = localIssues.filter((issue) => issue.category === "capability");
  const allIssues = [...localIssues, ...compileIssues];
  const fieldProps = (target: D0FieldTarget) => {
    const id = fieldId(target);
    const issues = allIssues.filter((issue) => issue.targets.some((item) => fieldId(item) === id));
    return { id, "aria-invalid": issues.some((issue) => issue.severity === "error") || undefined,
      "aria-describedby": issues.map((issue) => issue.id).join(" ") || undefined };
  };
  const draftProps = (field: keyof D0DesignDraft) => fieldProps(draftTarget(field));
  const rowProps = (row: number, field: keyof SampleSheetRow) => fieldProps({ step: "samples", row, field });

  const previewDeterminability: DeterminabilityState = useMemo(() => {
    if (invariantErrors.length) return "INVALID_GRAPH";
    if (capabilityErrors.length) return "OUT_OF_SCOPE";
    if (missingFacts.length || draft.allocationLevel === "UNKNOWN") {
      return "INSUFFICIENT_INFORMATION";
    }
    if (draft.independentlyAssigned === "UNKNOWN") return "CONDITIONALLY_DETERMINATE";
    if (draft.independentlyAssigned === "FALSE") return "INSUFFICIENT_INFORMATION";
    return "DETERMINATE";
  }, [capabilityErrors.length, draft.allocationLevel, draft.independentlyAssigned, invariantErrors.length, missingFacts.length]);

  const determinability = compileResult?.determinability ?? previewDeterminability;
  const selectedCanonicalEvidence = compileResult
    ? compileResult.block.evidence.find((item) => item.id === selectedCanonicalEvidenceId) ??
      compileResult.block.evidence[0]
    : undefined;

  const evidence = useMemo<D0Evidence[]>(
    () => [
      {
        id: "d0-evidence-question",
        title: text(language, "Domanda e target", "Question and target"),
        locator: "D0-WIZARD · scope.question",
        text: `${draft.question} Target: ${draft.inferenceTarget}.`,
        evidenceType: "USER_CONFIRMATION",
        origin: text(language, "Input del ricercatore", "Researcher input"),
      },
      {
        id: "d0-evidence-factor",
        title: text(language, "Fattore e contrasto", "Factor and contrast"),
        locator: `D0-WIZARD · factor.${factorId(draft.factorName)}`,
        text: `${draft.factorName}: ${draft.levelA} versus ${draft.levelB}. Allocation level: ${draft.allocationLevel}.`,
        evidenceType: "USER_CONFIRMATION",
        origin: text(language, "Input del ricercatore", "Researcher input"),
      },
      {
        id: "d0-evidence-independence",
        title: text(language, "Meccanismo di indipendenza", "Independence mechanism"),
        locator: "D0-WIZARD · core_profile.independence_mechanism",
        text: draft.independenceMechanism || text(language, "Non riportato.", "Not reported."),
        evidenceType: "USER_CONFIRMATION",
        origin: text(language, "Conferma esplicita richiesta", "Explicit confirmation required"),
      },
      {
        id: "d0-evidence-samplesheet",
        title: "SampleSheet D0",
        locator: sampleSheetLocator(rows.length),
        text: text(
          language,
          `${rows.length} righe prospettiche; ID, provenienza, pozzetto, livello del fattore, endpoint e lifecycle sono collegati per cella.`,
          `${rows.length} prospective rows; IDs, provenance, well, factor level, endpoint and lifecycle are linked by cell.`,
        ),
        evidenceType: "SAMPLE_METADATA",
        origin: text(language, "Tabella locale generata dal wizard", "Local table generated by the wizard"),
      },
      {
        id: "d0-evidence-endpoint",
        title: text(language, "Endpoint primario", "Primary endpoint"),
        locator: "D0-WIZARD · endpoint.primary",
        text: `${draft.endpointId}: ${draft.endpointName}; measured_on=${draft.measuredOn}.`,
        evidenceType: "USER_CONFIRMATION",
        origin: text(language, "Input del ricercatore", "Researcher input"),
      },
    ],
    [draft, language, rows.length],
  );

  const proofPremises = useMemo<ProofPremise[]>(
    () => [
      {
        id: "premise-allocation",
        expression: "not assignment_unknown()",
        label: text(language, "Livello di allocazione esplicito", "Explicit allocation level"),
        status: draft.allocationLevel === "UNKNOWN" ? "unresolved" : "satisfied",
        evidenceId: "d0-evidence-factor",
      },
      {
        id: "premise-independent",
        expression: "independently_assigned()",
        label: text(language, "Assegnazione indipendente confermata", "Independent assignment confirmed"),
        status:
          draft.independentlyAssigned === "TRUE"
            ? "satisfied"
            : draft.independentlyAssigned === "FALSE"
              ? "failed"
              : "unresolved",
        evidenceId: "d0-evidence-independence",
      },
      {
        id: "premise-mechanism",
        expression: "independence_mechanism != null",
        label: text(language, "Meccanismo operativo registrato", "Operational mechanism recorded"),
        status: draft.independenceMechanism.trim() ? "satisfied" : "unresolved",
        evidenceId: "d0-evidence-independence",
      },
      {
        id: "premise-sheet",
        expression: "samplesheet_invariants_valid()",
        label: text(language, "SampleSheet completa e coerente", "Complete and coherent SampleSheet"),
        status: invariantErrors.length ? "failed" : missingFacts.length ? "unresolved" : "satisfied",
        evidenceId: "d0-evidence-samplesheet",
      },
    ],
    [draft, invariantErrors.length, language, missingFacts.length],
  );

  const selectedEvidence =
    evidence.find((item) => item.id === selectedEvidenceId) ?? evidence[0];
  const counts = useMemo(() => lifecycleCounts(rows, draft), [draft, rows]);

  const resetCompilation = () => {
    compileGeneration.current += 1;
    setCompileResult(null);
    setCompileError(null);
    setCompileIssues([]);
    setSelectedCanonicalEvidenceId(null);
    setCompiling(false);
  };

  const updateDraft = <Field extends keyof D0DesignDraft>(
    field: Field,
    value: D0DesignDraft[Field],
  ) => {
    if (field === "levelA" || field === "levelB") {
      const previous = draft[field];
      setRows((current) =>
        current.map((row) =>
          row.factorLevel === previous ? rowIdentity.update(row, { factorLevel: String(value) }) : row,
        ),
      );
    }
    if (field === "endpointId") {
      setRows((current) => current.map((row) => rowIdentity.update(row, { endpointId: String(value) })));
    }
    setDraft((current) => ({ ...current, [field]: value }));
    resetCompilation();
  };

  const updateRow = <Field extends keyof SampleSheetRow>(
    index: number,
    field: Field,
    value: SampleSheetRow[Field],
  ) => {
    setRows((current) =>
      current.map((row, rowIndex) => (rowIndex === index ? rowIdentity.update(row, { [field]: value }) : row)),
    );
    resetCompilation();
  };

  const addRow = () => {
    setRows((current) => [...current, createSampleRow(current, draft.endpointId)]);
    resetCompilation();
  };

  const removeRow = (index: number) => {
    setRows((current) => current.filter((_, rowIndex) => rowIndex !== index));
    resetCompilation();
  };

  const compileCanonical = async () => {
    const generation = compileGeneration.current + 1;
    compileGeneration.current = generation;
    setCompiling(true);
    setCompileError(null);
    setCompileIssues([]);
    setCompileResult(null);
    const timepoints = [...new Set(rows.map((row) => row.timepoint.trim()).filter(Boolean))];
    const payload: ProspectiveD0CompilePayload = {
      draft: {
        experimentBlockId,
        title: draft.question,
        question: draft.question,
        inferenceTarget: draft.inferenceTarget,
        factorName: draft.factorName,
        factorKind: draft.factorKind,
        levelA: draft.levelA,
        levelB: draft.levelB,
        endpointName: draft.endpointName,
        endpointId: draft.endpointId,
        measuredOn: draft.measuredOn,
        allocationLevel: draft.allocationLevel,
        applicationLevel: draft.applicationLevel,
        independentlyAssigned: draft.independentlyAssigned,
        independenceMechanism: nullIfBlank(draft.independenceMechanism),
        sharedEnvironment: nullIfBlank(draft.sharedEnvironment)
          ? [draft.sharedEnvironment.trim()]
          : [],
        targetBiologicalUnit: draft.targetBiologicalUnit,
        estimand: {
          effectMeasure: draft.effectMeasure,
          targetPopulationOrUnit: draft.estimandTargetPopulation,
          generalizationLevel: draft.generalizationLevel,
          timepoint: timepoints.length === 1 ? timepoints[0] : null,
          condition: nullIfBlank(draft.estimandCondition),
        },
        reviewerRole: draft.reviewerRole,
      },
      rows: rows.map((row) => {
        const excluded = row.lifecycleStatus === "excluded";
        return {
          sampleId: row.sampleId,
          sourceId: nullIfBlank(row.sourceId),
          preparationId: nullIfBlank(row.preparationId),
          cultureId: nullIfBlank(row.cultureId),
          plateId: nullIfBlank(row.plateId),
          wellId: nullIfBlank(row.wellId),
          factorLevel: row.factorLevel,
          batchId: nullIfBlank(row.batchId),
          extraFields: {
            day_id: nullIfBlank(row.dayId),
            operator_id: nullIfBlank(row.operatorId),
            incubator_id: nullIfBlank(row.incubatorId),
          },
          timepoint: nullIfBlank(row.timepoint),
          endpointId: nullIfBlank(row.endpointId),
          lifecycleStatus: row.lifecycleStatus,
          exclusionReason: excluded ? nullIfBlank(row.exclusionReason) : null,
          exclusionPhase: excluded ? exclusionPhase(row.exclusionReason) : null,
          exclusionPrespecified: "UNKNOWN" as const,
          exclusionAuthorRole: excluded ? exclusionAuthorRole(row.exclusionReason) : null,
          exclusionImpact: null,
          fileRef: nullIfBlank(row.fileRef),
        };
      }),
      language,
      rulesetId: D0_RULESET_ID,
      rulesetVersion: D0_RULESET_VERSION,
    };
    try {
      const result = await compileProspectiveD0(payload);
      if (compileGeneration.current === generation) {
        setCompileResult(result);
        setCompileIssues(canonicalIssues(result.issues, rows));
        setSelectedCanonicalEvidenceId(result.block.evidence[0]?.id ?? null);
      }
    } catch (error) {
      if (compileGeneration.current !== generation) return;
      if (error instanceof ApiError) {
        const detail = error.detail;
        setCompileIssues(canonicalIssues(typeof detail === "object" && detail && "issues" in detail ? detail.issues : [], rows));
        const detailCode =
          typeof detail === "object" && detail && "code" in detail
            ? String(detail.code)
            : "";
        setCompileError({
          message: text(
            language,
            "Il motore locale ha rifiutato i dati: controlla i problemi elencati e riprova.",
            "The local engine rejected the data: check the problems listed and try again.",
          ),
          technical: [detailCode || error.message, `[HTTP ${error.status}]`]
            .filter(Boolean)
            .join(" · "),
        });
      } else {
        setCompileError({
          message: text(
            language,
            "Il motore locale non è raggiungibile: resta solo l’anteprima, che non è il risultato finale.",
            "The local engine is unreachable: only the preview remains, and it is not the final result.",
          ),
        });
      }
    } finally {
      if (compileGeneration.current === generation) setCompiling(false);
    }
  };

  const goNext = () => setStep(STEPS[Math.min(currentStep + 1, STEPS.length - 1)]);
  const goBack = () => setStep(STEPS[Math.max(currentStep - 1, 0)]);

  const nCopy = (value: "yes" | "branch" | "no") => {
    if (value === "yes") return text(language, "Sì", "Yes");
    if (value === "branch") return text(language, "Solo per ramo", "Per branch only");
    return text(language, "No", "No");
  };

  return (
    <section
      id="d0-panel"
      className={`panel d0-workspace ${active ? "focused-panel" : ""}`}
      aria-labelledby="d0-heading"
    >
      <div className="d0-heading">
        <div>
          <h1 id="d0-heading">
            {text(language, "Pianifica un esperimento su piastra", "Plan a plate experiment")}
          </h1>
          <p>
            {text(
              language,
              "Modello semplice per colture cellulari in piastra: un fattore con due livelli e un endpoint. N-Truth ricava da solo se unità sperimentale e n si possono determinare: non lo scegli tu, e non equivale ad approvare il disegno.",
              "A simple template for cell cultures in plates: one factor with two levels and one endpoint. N-Truth works out by itself whether the experimental unit and n can be determined: you do not choose it, and it is not approval of the design.",
            )}
          </p>
        </div>
        <div className="d0-scope-chips" aria-label={text(language, "Cosa copre questo modello", "What this template covers")}>
          <span><FlaskConical size={14} /> {text(language, "Colture + piastre", "Cultures + plates")}</span>
          <span>1 {text(language, "fattore", "factor")}</span>
          <span>2 {text(language, "livelli", "levels")}</span>
          <span>1 endpoint</span>
        </div>
      </div>

      <nav className="d0-stepper" aria-label={text(language, "Passi della pianificazione", "Planning steps")}>
        {STEPS.map((item, index) => {
          const labels = [
            text(language, "Domanda", "Question"),
            text(language, "Disegno", "Design"),
            text(language, "Campioni", "Samples"),
            text(language, "Verifica", "Review"),
          ];
          return (
            <button
              key={item}
              className={step === item ? "active" : index < currentStep ? "complete" : ""}
              onClick={() => setStep(item)}
              aria-current={step === item ? "step" : undefined}
            >
              <span>{index < currentStep ? <Check size={14} /> : index + 1}</span>
              {labels[index]}
            </button>
          );
        })}
      </nav>

      <div className="d0-layout">
        <div className="d0-step-content">
          {localIssues.length > 0 && <div className="d0-validation-list" aria-label={text(language, "Errori nella bozza", "Errors in the draft")}>
            <div><strong>{text(language, "Da sistemare prima di procedere", "To fix before you continue")}</strong>
              <ValidationSummary issues={localIssues} language={language} onNavigate={navigateToField} />
            </div>
          </div>}
          {(compileError || compileIssues.length > 0) && <div className="d0-validation-list" role={compileError ? "alert" : undefined}>
            <div><strong>{compileError ? text(language, "Il motore locale non ha completato il calcolo", "The local engine did not complete the computation") : text(language, "Problemi da risolvere", "Problems to resolve")}</strong>
              {compileError && <p>{compileError.message}</p>}
              {compileError?.technical && <TechnicalDetails language={language}><p><code>{compileError.technical}</code></p></TechnicalDetails>}
              <ValidationSummary issues={compileIssues} language={language} onNavigate={navigateToField} />
            </div>
          </div>}
          {step === "scope" && (
            <div className="d0-form-section">
              <div className="d0-section-title">
                <div><h2>{text(language, "La domanda dell’esperimento", "The experiment question")}</h2></div>
                <span className="d0-fixed-badge">{text(language, "Modello fisso", "Fixed template")}</span>
              </div>
              <div className="d0-domain-callout">
                <ClipboardList size={19} />
                <div><strong>{text(language, "Tipo di esperimento", "Experiment type")}</strong><span>{text(language, "Colture cellulari · piastra multipozzetto · confronto tra due livelli di un fattore", "Cell cultures · multi-well plate · comparison of two levels of one factor")}</span></div>
              </div>
              <div className="d0-field-grid">
                <label className="field-label d0-wide">
                  <span>{text(language, "Domanda primaria", "Primary question")} <span aria-hidden="true">*</span></span>
                  <textarea {...draftProps("question")} aria-required="true" value={draft.question} rows={2} onChange={(event) => updateDraft("question", event.target.value)} />
                </label>
                <label className="field-label d0-wide">
                  <span>{text(language, "Su cosa vuoi trarre la conclusione", "What you want to draw conclusions about")} <span aria-hidden="true">*</span></span>
                  <input {...draftProps("inferenceTarget")} aria-required="true" value={draft.inferenceTarget} onChange={(event) => updateDraft("inferenceTarget", event.target.value)} />
                  <small>{text(language, "Indica a quale popolazione o insieme di unità si estende il confronto.", "State the population or set of units the comparison extends to.")}</small>
                </label>
              </div>
            </div>
          )}

          {step === "profile" && (
            <div className="d0-form-section">
              <div className="d0-section-title">
                <div><h2>{text(language, "Fattore, assegnazione ed endpoint", "Factor, assignment and endpoint")}</h2></div>
                <span className="d0-fixed-badge">{text(language, "1 fattore · 2 livelli · 1 endpoint", "1 factor · 2 levels · 1 endpoint")}</span>
              </div>
              <div className="d0-field-grid">
                <label className="field-label">
                  {text(language, "Fattore primario", "Primary factor")} *
                  <input {...draftProps("factorName")} aria-label={text(language, "Fattore primario", "Primary factor")} value={draft.factorName} onChange={(event) => updateDraft("factorName", event.target.value)} />
                </label>
                <label className="field-label">
                  <span>{text(language, "Tipo di fattore", "Factor type")} * <TechToken>factor_kind</TechToken></span>
                  <select {...draftProps("factorKind")} aria-label={text(language, "Tipo di fattore", "Factor type")} value={draft.factorKind} onChange={(event) => updateDraft("factorKind", event.target.value as D0DesignDraft["factorKind"])}>
                    <option value="treatment">{text(language, "Trattamento", "Treatment")}</option><option value="genotype">{text(language, "Genotipo", "Genotype")}</option><option value="dose">Dose</option><option value="time">{text(language, "Tempo", "Time")}</option><option value="diet">{text(language, "Dieta", "Diet")}</option><option value="other">{text(language, "Altro", "Other")}</option><option value="unknown">{text(language, "Non noto", "Unknown")}</option>
                  </select>
                </label>
                <div className="d0-readonly-field"><span>{text(language, "Numero fattori", "Factor count")}</span><strong>1</strong><small>{text(language, "Fisso in questo modello", "Fixed in this template")}</small></div>
                <label className="field-label">
                  {text(language, "Livello A", "Level A")} *
                  <input {...draftProps("levelA")} value={draft.levelA} onChange={(event) => updateDraft("levelA", event.target.value)} />
                </label>
                <label className="field-label">
                  {text(language, "Livello B", "Level B")} *
                  <input {...draftProps("levelB")} value={draft.levelB} onChange={(event) => updateDraft("levelB", event.target.value)} />
                </label>
                <label className="field-label">
                  <span>{text(language, "Unità a cui assegni il trattamento", "Unit you assign the treatment to")} * <TechToken>allocation_level</TechToken></span>
                  <select {...draftProps("allocationLevel")} aria-label={text(language, "Unità a cui assegni il trattamento", "Unit you assign the treatment to")} value={draft.allocationLevel} onChange={(event) => updateDraft("allocationLevel", event.target.value as D0DesignDraft["allocationLevel"])}>
                    <option value="Well">{text(language, "Pozzetto", "Well")}</option><option value="Plate">{text(language, "Piastra", "Plate")}</option><option value="UNKNOWN">{text(language, "Non noto", "Unknown")}</option>
                  </select>
                </label>
                <label className="field-label">
                  <span>{text(language, "Unità su cui applichi il trattamento", "Unit you apply the treatment to")} <TechToken>application_level</TechToken></span>
                  <select {...draftProps("applicationLevel")} aria-label={text(language, "Unità su cui applichi il trattamento", "Unit you apply the treatment to")} value={draft.applicationLevel} onChange={(event) => updateDraft("applicationLevel", event.target.value as D0DesignDraft["applicationLevel"])}>
                    <option value="Well">{text(language, "Pozzetto", "Well")}</option><option value="Plate">{text(language, "Piastra", "Plate")}</option><option value="UNKNOWN">{text(language, "Non noto", "Unknown")}</option>
                  </select>
                </label>
                <label className="field-label">
                  <span>{text(language, "Ogni unità è stata assegnata in modo indipendente?", "Was each unit assigned independently?")} * <TechToken>independently_assigned</TechToken></span>
                  <select {...draftProps("independentlyAssigned")} aria-label={text(language, "Ogni unità è stata assegnata in modo indipendente?", "Was each unit assigned independently?")} value={draft.independentlyAssigned} onChange={(event) => updateDraft("independentlyAssigned", event.target.value as D0DesignDraft["independentlyAssigned"])}>
                    <option value="TRUE">{text(language, "Sì", "Yes")}</option><option value="FALSE">No</option><option value="UNKNOWN">{text(language, "Non so", "I don't know")}</option>
                  </select>
                  <small>{text(language, "Obbligatorio. Avere codici diversi non dimostra che le unità siano indipendenti.", "Required. Having different IDs does not show that units are independent.")}</small>
                </label>
                <label className="field-label">
                  <span>{text(language, "Come hai garantito l’indipendenza", "How you ensured independence")} {draft.independentlyAssigned === "TRUE" ? "*" : ""} <TechToken>independence_mechanism</TechToken></span>
                  <textarea {...draftProps("independenceMechanism")} aria-label={text(language, "Come hai garantito l’indipendenza", "How you ensured independence")} value={draft.independenceMechanism} rows={2} onChange={(event) => updateDraft("independenceMechanism", event.target.value)} />
                  <small>{text(language, "es. randomizzazione documentata dei pozzetti prima del trattamento", "e.g. documented randomisation of wells before treatment")}</small>
                </label>
                <label className="field-label d0-wide">
                  <span>{text(language, "Cosa condividono le unità", "What the units share")} <TechToken>shared_environment</TechToken></span>
                  <input {...draftProps("sharedEnvironment")} aria-label={text(language, "Cosa condividono le unità", "What the units share")} value={draft.sharedEnvironment} onChange={(event) => updateDraft("sharedEnvironment", event.target.value)} />
                  <small>{text(language, "es. stessa piastra, incubatore, giornata di acquisizione", "e.g. same plate, incubator, acquisition day")}</small>
                </label>
                <label className="field-label">
                  {text(language, "Endpoint primario", "Primary endpoint")} *
                  <input {...draftProps("endpointName")} value={draft.endpointName} onChange={(event) => updateDraft("endpointName", event.target.value)} />
                </label>
                <label className="field-label">
                  <span>{text(language, "Codice dell’endpoint", "Endpoint ID")} * <TechToken>endpoint_id</TechToken></span>
                  <input {...draftProps("endpointId")} aria-label={text(language, "Codice dell’endpoint", "Endpoint ID")} value={draft.endpointId} onChange={(event) => updateDraft("endpointId", event.target.value)} />
                </label>
                <div className="d0-readonly-field"><span>{text(language, "Misurato su", "Measured on")} <TechToken>measured_on</TechToken></span><strong>{text(language, "Pozzetto", "Well")}</strong><small>{text(language, "Un solo endpoint primario in questo modello", "One primary endpoint in this template")}</small></div>
                <div className="d0-readonly-field"><span>{text(language, "Confronto principale", "Main comparison")}</span><strong>{draft.levelA || "A"} vs {draft.levelB || "B"}</strong><small>{text(language, "Derivato dai due livelli", "Derived from the two levels")}</small></div>
                <label className="field-label">
                  <span>{text(language, "Unità biologica su cui vuoi concludere", "Biological unit you want to conclude about")} * <TechToken>target_biological_unit</TechToken></span>
                  <select {...draftProps("targetBiologicalUnit")} aria-label={text(language, "Unità biologica su cui vuoi concludere", "Biological unit you want to conclude about")} value={draft.targetBiologicalUnit} onChange={(event) => updateDraft("targetBiologicalUnit", event.target.value as D0DesignDraft["targetBiologicalUnit"])}>
                    <option value="Well">{text(language, "Pozzetto", "Well")}</option><option value="Plate">{text(language, "Piastra", "Plate")}</option>
                  </select>
                </label>
                <label className="field-label">
                  <span>{text(language, "Misura dell’effetto", "Effect measure")} * <TechToken>effect_measure</TechToken></span>
                  <input {...draftProps("effectMeasure")} aria-label={text(language, "Misura dell’effetto", "Effect measure")} value={draft.effectMeasure} onChange={(event) => updateDraft("effectMeasure", event.target.value)} />
                </label>
                <label className="field-label d0-wide">
                  <span>{text(language, "A chi si applica la conclusione", "Who the conclusion applies to")} * <TechToken>target_population_or_unit</TechToken></span>
                  <input {...draftProps("estimandTargetPopulation")} aria-label={text(language, "A chi si applica la conclusione", "Who the conclusion applies to")} value={draft.estimandTargetPopulation} onChange={(event) => updateDraft("estimandTargetPopulation", event.target.value)} />
                </label>
                <label className="field-label">
                  <span>{text(language, "Fino a dove generalizzi", "How far you generalise")} * <TechToken>generalization_level</TechToken></span>
                  <input {...draftProps("generalizationLevel")} aria-label={text(language, "Fino a dove generalizzi", "How far you generalise")} value={draft.generalizationLevel} onChange={(event) => updateDraft("generalizationLevel", event.target.value)} />
                </label>
                <label className="field-label">
                  <span>{text(language, "Condizione dell’effetto (facoltativa)", "Condition of the effect (optional)")} <TechToken>estimand_condition</TechToken></span>
                  <input {...draftProps("estimandCondition")} aria-label={text(language, "Condizione dell’effetto (facoltativa)", "Condition of the effect (optional)")} value={draft.estimandCondition} onChange={(event) => updateDraft("estimandCondition", event.target.value)} />
                </label>
                <label className="field-label">
                  <span>{text(language, "Il tuo ruolo", "Your role")} * <TechToken>reviewer_role</TechToken></span>
                  <input {...draftProps("reviewerRole")} aria-label={text(language, "Il tuo ruolo", "Your role")} value={draft.reviewerRole} onChange={(event) => updateDraft("reviewerRole", event.target.value)} />
                </label>
              </div>
            </div>
          )}

          {step === "samples" && (
            <div className="d0-form-section">
              <div className="d0-section-title">
                <div><h2>{text(language, "Elenco dei campioni (sample sheet)", "Sample sheet")}</h2></div>
                <button className="button secondary compact" onClick={addRow}><Plus size={15} /> {text(language, "Aggiungi riga", "Add row")}</button>
              </div>
              <p className="d0-instruction">
                {text(language, "Una riga per campione. Le colonne source_id e preparation_id devono esserci, ma una cella può restare vuota se il dato manca: non usare NULL, unknown o altri segnaposto. Compila day_id, operator_id e incubator_id quando potrebbero spiegare differenze tra i gruppi; usa codici, mai nomi di persone. Codici diversi non dimostrano che le unità siano indipendenti.", "One row per sample. The source_id and preparation_id columns must be present, but a cell may stay blank when the value is missing: do not use NULL, unknown or other placeholders. Fill in day_id, operator_id and incubator_id when they could explain differences between groups; use codes, never people's names. Different IDs do not show that units are independent.")}
              </p>
              <div className="d0-table-wrap">
                <table className="d0-sample-table" aria-label="SampleSheet D0">
                  <thead><tr>
                    {SAMPLE_COLUMNS.map(([plainIt, plainEn, key, mark]) => <th key={key}><span className="th-plain">{text(language, plainIt, plainEn)}{mark}</span><code>{key === "factor_level" ? dynamicFactorColumn : key}</code></th>)}<th><span className="sr-only">{text(language, "Azioni", "Actions")}</span></th>
                  </tr></thead>
                  <tbody>
                    {rows.map((row, index) => (
                      <tr key={rowIdentity.key(row)}>
                        <td><input {...rowProps(index, "sampleId")} aria-label={`sample_id ${index + 1}`} value={row.sampleId} onChange={(event) => updateRow(index, "sampleId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "sourceId")} aria-label={`source_id ${index + 1}`} value={row.sourceId} onChange={(event) => updateRow(index, "sourceId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "preparationId")} aria-label={`preparation_id ${index + 1}`} value={row.preparationId} onChange={(event) => updateRow(index, "preparationId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "cultureId")} aria-label={`culture_id ${index + 1}`} value={row.cultureId} onChange={(event) => updateRow(index, "cultureId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "plateId")} aria-label={`plate_id ${index + 1}`} value={row.plateId} onChange={(event) => updateRow(index, "plateId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "wellId")} aria-label={`well_id ${index + 1}`} value={row.wellId} onChange={(event) => updateRow(index, "wellId", event.target.value)} /></td>
                        <td><select {...rowProps(index, "factorLevel")} aria-label={`${dynamicFactorColumn} ${index + 1}`} value={row.factorLevel} onChange={(event) => updateRow(index, "factorLevel", event.target.value)}><option value="">{text(language, "Non riportato", "Not reported")}</option>{[...new Set([draft.levelA, draft.levelB, row.factorLevel].filter(Boolean))].map((level) => <option key={level} value={level}>{level}</option>)}</select></td>
                        <td><input {...rowProps(index, "batchId")} aria-label={`batch_id ${index + 1}`} value={row.batchId} onChange={(event) => updateRow(index, "batchId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "dayId")} aria-label={`day_id ${index + 1}`} value={row.dayId} onChange={(event) => updateRow(index, "dayId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "operatorId")} aria-label={`operator_id ${index + 1}`} value={row.operatorId} onChange={(event) => updateRow(index, "operatorId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "incubatorId")} aria-label={`incubator_id ${index + 1}`} value={row.incubatorId} onChange={(event) => updateRow(index, "incubatorId", event.target.value)} /></td>
                        <td><input {...rowProps(index, "timepoint")} aria-label={`timepoint ${index + 1}`} value={row.timepoint} onChange={(event) => updateRow(index, "timepoint", event.target.value)} /></td>
                        <td><input {...rowProps(index, "endpointId")} aria-label={`endpoint_id ${index + 1}`} value={row.endpointId} onChange={(event) => updateRow(index, "endpointId", event.target.value)} /></td>
                        <td><select {...rowProps(index, "lifecycleStatus")} aria-label={`lifecycle_status ${index + 1}`} value={row.lifecycleStatus} onChange={(event) => updateRow(index, "lifecycleStatus", event.target.value as LifecycleStatus)}>{LIFECYCLE_STATUSES.map((status) => <option key={status}>{status}</option>)}</select></td>
                        <td><input {...rowProps(index, "exclusionReason")} aria-label={`exclusion_reason ${index + 1}`} value={row.exclusionReason} disabled={row.lifecycleStatus !== "excluded"} placeholder="post-treatment | autore: …" onChange={(event) => updateRow(index, "exclusionReason", event.target.value)} /></td>
                        <td><input {...rowProps(index, "fileRef")} aria-label={`file_ref ${index + 1}`} value={row.fileRef} onChange={(event) => updateRow(index, "fileRef", event.target.value)} /></td>
                        <td><button className="d0-icon-button" aria-label={`${text(language, "Rimuovi riga", "Remove row")} ${index + 1}`} disabled={rows.length <= 2} onClick={() => removeRow(index)}><Trash2 size={14} /></button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <details className="d0-schema-details">
                <summary>{text(language, "Cosa va in ogni colonna", "What goes in each column")}</summary>
                <div className="d0-table-wrap"><table><thead><tr><th>{text(language, "Colonna", "Column")}</th><th>{text(language, "Tipo", "Type")}</th><th>{text(language, "Obbligo", "Requirement")}</th><th>{text(language, "Nota", "Note")}</th></tr></thead><tbody>{SAMPLE_SCHEMA.map(([name, type, requirement, note]) => <tr key={name}><td><code>{name}</code></td><td>{type}</td><td>{requirement}</td><td>{note}</td></tr>)}</tbody></table></div>
              </details>
            </div>
          )}

          {step === "review" && (
            <div className="d0-review">
              <div className="d0-section-title">
                <div><h2>{text(language, "Verifica e risultato", "Check and result")}</h2></div>
                <button className="button primary" disabled={compiling} onClick={() => void compileCanonical()}><Check size={16} /> {compiling ? text(language, "Calcolo in corso…", "Computing…") : text(language, "Calcola con il motore locale", "Compute with the local engine")}</button>
              </div>
              <div className={`d0-compile-result state-${determinability.toLocaleLowerCase()}`} role="status">
                <div><span>{compileResult ? text(language, "Risultato del motore locale", "Local engine result") : text(language, "Anteprima: controllo rapido, non definitivo", "Preview: quick check, not final")}</span><strong>{TYPED_STATE_LABEL[determinability] ? text(language, TYPED_STATE_LABEL[determinability].it, TYPED_STATE_LABEL[determinability].en) : determinability}</strong> <TechToken>{determinability}</TechToken></div>
                <p>{STATE_COPY.find((item) => item.state === determinability)?.[language === "it" ? "outputIt" : "outputEn"]}</p>
                {!compileResult && <small>{text(language, "Questo valore si aggiorna mentre scrivi ed è solo un controllo rapido. Premi «Calcola con il motore locale» per il risultato vero e proprio.", "This value updates as you type and is only a quick check. Press “Compute with the local engine” for the actual result.")}</small>}
                <small>{text(language, "Poter ricavare unità sperimentale e n non significa che il disegno sia approvato, né è un giudizio scientifico.", "Being able to work out the experimental unit and n does not mean the design is approved, nor is it a scientific judgement.")}</small>
              </div>

              {compileResult && (
                <section className="d0-result-section" aria-labelledby="canonical-d0-heading">
                  <div className="d0-subheading"><div><h3 id="canonical-d0-heading">{text(language, "Dettaglio del risultato", "Result details")}</h3></div><span className={`rule-outcome outcome-${compileResult.ready_for_handoff ? "fired" : "abstained"}`}><PlainTyped language={language} token={compileResult.ready_for_handoff ? "READY" : "WITHHELD"} /></span></div>
                  <div className="d0-scope-band">
                    <span><strong>{text(language, "Il modello copre il caso?", "Does the template cover the case?")}</strong> <TechToken>{compileResult.capability.status}</TechToken></span>
                    <span><strong>{text(language, "Controlli di coerenza", "Consistency checks")}</strong> <TechToken>{compileResult.verification.status}</TechToken></span>
                    <span><strong>{text(language, "Dove resta il risultato", "Where the result is kept")}</strong> <TechToken>{compileResult.session_persistence}</TechToken></span>
                    <span><strong>{text(language, "Validazione scientifica", "Scientific validation")}</strong> <TechToken>{compileResult.scientific_validation_status}</TechToken></span>
                  </div>
                  <TechnicalDetails language={language}>
                    <p><strong>compilation_id:</strong> <code>{compileResult.compilation_id}</code> · <strong>ruleset:</strong> <code>{`${D0_RULESET_ID}@${D0_RULESET_VERSION}`}</code> · <strong>SHA-256:</strong> <code>{compileResult.ruleset_checksum.slice(0, 16)}…</code></p>
                  </TechnicalDetails>
                  {(compileResult.capability.reason_codes.length > 0 || compileResult.capability.details.length > 0) && (
                    <div className="d0-validation-list">
                      <AlertTriangle size={18} />
                      <div><strong>{text(language, "Perché il modello non copre del tutto il caso", "Why the template does not fully cover the case")}</strong><ul>{compileResult.capability.reason_codes.map((code) => <li key={code}><code>{code}</code></li>)}{compileResult.capability.details.map((detail) => <li key={detail}>{detail}</li>)}</ul></div>
                    </div>
                  )}
                  {(compileResult.verification.violations.length > 0 || compileResult.verification.warnings.length > 0) && (
                    <div className="d0-validation-list">
                      <AlertTriangle size={18} />
                      <div><strong>{text(language, "Problemi di coerenza trovati", "Consistency problems found")}</strong><ul>{[...compileResult.verification.violations, ...compileResult.verification.warnings].map((violation, index) => <li key={`${violation.code}-${index}`}><code>{violation.code}</code> · {violation.message}</li>)}</ul></div>
                    </div>
                  )}
                  {compileResult.block.unit_assessments.length > 0 && (
                    <div className="d0-table-wrap">
                      <table className="d0-count-table" aria-label={text(language, "Unità e n calcolati", "Computed units and n")}>
                        <thead><tr><th>{text(language, "Gruppo · endpoint · timepoint", "Group · endpoint · timepoint")}</th><th>{text(language, "Unità", "Units")}</th><th>n</th><th>{text(language, "Si può concludere?", "Can you conclude?")}</th><th>{text(language, "Fonte", "Source")}</th></tr></thead>
                        <tbody>{compileResult.block.unit_assessments.map((assessment) => <tr key={assessment.id}><td>{assessment.scope.group ?? "—"} · {assessment.scope.endpoint_id ?? "—"} · {assessment.scope.timepoint ?? "—"}</td><td>bio={assessment.biological_unit ?? "—"}; allocation={assessment.allocation_unit_candidate ?? "—"}; EU={assessment.experimental_unit ?? "—"}; obs={assessment.observational_unit ?? "—"}; analytical={assessment.analytical_unit ?? "—"}</td><td>planned={assessment.n_planned ?? "—"}; independent={assessment.n_independent ?? "—"}; sources={assessment.biological_source_count ?? "—"}</td><td>{assessment.inferability}</td><td>{assessment.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</td></tr>)}</tbody>
                      </table>
                      {compileResult.block.unit_assessments.flatMap((assessment) => assessment.conditional_scenarios).map((scenario) => <div key={`${scenario.rule_id}-${scenario.conditional_on}`} className="d0-validation-list"><AlertTriangle size={18} /><div><strong>{text(language, "Il risultato dipende da questa risposta", "The result depends on this answer")}</strong> <TechToken>{scenario.rule_id}</TechToken><p>{scenario.question}</p><p><code>if_confirmed</code> {JSON.stringify(scenario.if_confirmed)} · <code>if_rejected</code> {JSON.stringify(scenario.if_rejected)}</p>{scenario.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</div></div>)}
                    </div>
                  )}
                  {compileResult.block.count_records.length > 0 && (
                    <div className="d0-table-wrap">
                      <table className="d0-count-table" aria-label={text(language, "Conteggi calcolati", "Computed counts")}>
                        <thead><tr><th>{text(language, "Tipo", "Kind")}</th><th>{text(language, "Unità · gruppo · fase", "Unit · group · phase")}</th><th>{text(language, "Valore", "Value")}</th><th>{text(language, "Precisione", "Precision")}</th><th>{text(language, "Fonte", "Source")}</th></tr></thead>
                        <tbody>{compileResult.block.count_records.map((count) => <tr key={count.count_id}><td><code>{count.kind}</code></td><td>{count.scope.unit_type ?? "—"} · {count.scope.group_or_level ?? "—"} · {count.scope.lifecycle ?? "—"}</td><td>{count.value ?? "—"}</td><td>{count.quantifier}</td><td>{count.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</td></tr>)}</tbody>
                      </table>
                    </div>
                  )}
                  {compileResult.block.alerts.length > 0 && (
                    <div className="d0-validation-list">
                      <AlertTriangle size={18} />
                      <div><strong>{text(language, "Avvisi", "Warnings")}</strong><ul>{compileResult.block.alerts.map((alert) => <li key={alert.id}><code>{alert.rule_id}</code> · {alert.severity} · {alert.message} {alert.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</li>)}</ul></div>
                    </div>
                  )}
                  {compileResult.block.contradictions.length > 0 && (
                    <div className="d0-validation-list">
                      <AlertTriangle size={18} />
                      <div><strong>{text(language, "Informazioni in contrasto (restano entrambe visibili)", "Conflicting information (both stay visible)")}</strong><ul>{compileResult.block.contradictions.map((contradiction) => <li key={contradiction.id}>{contradiction.description}<ul>{contradiction.retained_interpretations.map((interpretation) => <li key={interpretation}>{interpretation}</li>)}</ul>{contradiction.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</li>)}</ul></div>
                    </div>
                  )}
                  {compileResult.block.questions.length > 0 && (
                    <div className="d0-validation-list">
                      <AlertTriangle size={18} />
                      <div><strong>{text(language, "Domande da chiarire", "Questions to clarify")}</strong><ul>{compileResult.block.questions.slice(0, 8).map((question) => <li key={question.id}>{question.text}{question.missing_field ? <> · <code>{question.missing_field}</code></> : null}</li>)}</ul></div>
                    </div>
                  )}
                  {compileResult.rule_evaluations.some((evaluation) => evaluation.outcome !== "not_applicable") && (
                    <details className="d0-schema-details">
                      <summary>{text(language, "Regole valutate", "Rules evaluated")}</summary>
                      <div className="d0-table-wrap"><table><thead><tr><th>{text(language, "Regola", "Rule")}</th><th>{text(language, "Esito", "Outcome")}</th><th>{text(language, "Ambito", "Scope")}</th><th>{text(language, "Perché non applicata / eccezione", "Why not applied / exception")}</th><th>{text(language, "Fonte", "Source")}</th></tr></thead><tbody>{compileResult.rule_evaluations.filter((evaluation) => evaluation.outcome !== "not_applicable").map((evaluation, index) => <tr key={`${evaluation.rule_id}-${evaluation.scope_label}-${index}`}><td><code>{evaluation.rule_id}@{evaluation.rule_version}</code></td><td>{evaluation.outcome}</td><td>{evaluation.scope_label || "—"}</td><td>{evaluation.triggered_abstention ?? evaluation.triggered_exception ?? (evaluation.evidence_gap.join(", ") || "—")}</td><td>{Array.from(new Set(evaluation.premise_trace.flatMap((premise) => premise.evidence_ids))).map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</td></tr>)}</tbody></table></div>
                    </details>
                  )}
                  <details className="d0-schema-details">
                    <summary>{text(language, "Struttura calcolata (nodi e relazioni)", "Computed structure (nodes and relations)")}</summary>
                    <div className="d0-table-wrap"><table aria-label={text(language, "Nodi della struttura", "Structure nodes")}><thead><tr><th>node_id</th><th>type</th><th>label</th><th>evidence</th></tr></thead><tbody>{compileResult.block.hierarchy.nodes.map((node) => <tr key={node.id}><td><code>{node.id}</code></td><td>{node.type}</td><td>{node.label}</td><td>{node.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</td></tr>)}</tbody></table></div>
                    <div className="d0-table-wrap"><table aria-label={text(language, "Relazioni della struttura", "Structure relations")}><thead><tr><th>type</th><th>source</th><th>target</th><th>evidence</th></tr></thead><tbody>{compileResult.block.hierarchy.relations.map((relation) => <tr key={relation.id}><td>{relation.type}</td><td><code>{relation.source}</code></td><td><code>{relation.target}</code></td><td>{relation.evidence_ids.map((evidenceId) => <button key={evidenceId} className="link-button" onClick={() => setSelectedCanonicalEvidenceId(evidenceId)}>{evidenceId}</button>)}</td></tr>)}</tbody></table></div>
                  </details>
                  {selectedCanonicalEvidence && (
                    <section className="d0-result-section d0-evidence-view" aria-labelledby="canonical-evidence-heading">
                      <div className="d0-subheading"><div><h4 id="canonical-evidence-heading">{text(language, "Passaggio di origine", "Source passage")}</h4></div><FileText size={18} /></div>
                      <div className="source-locator"><Link2 size={14} /> {canonicalEvidenceLocator(selectedCanonicalEvidence)}</div>
                      <blockquote>{selectedCanonicalEvidence.text}</blockquote>
                      <div className="d0-evidence-meta"><span>{selectedCanonicalEvidence.evidence_type ?? "UNSPECIFIED"}</span><span>{selectedCanonicalEvidence.extraction_method ?? selectedCanonicalEvidence.parser_version}</span></div>
                      <div className="d0-evidence-index" aria-label={text(language, "Indice dei passaggi", "Passage index")}>{compileResult.block.evidence.map((evidenceItem) => <button key={evidenceItem.id} className={evidenceItem.id === selectedCanonicalEvidence.id ? "active" : ""} onClick={() => setSelectedCanonicalEvidenceId(evidenceItem.id)}>{evidenceItem.id}</button>)}</div>
                    </section>
                  )}
                  <small>{text(language, "Il risultato resta in memoria solo finché il motore locale è attivo. Non certifica la validità scientifica, la potenza o la scelta del test statistico.", "The result stays in memory only while the local engine runs. It does not certify scientific validity, power, or the choice of statistical test.")}</small>
                </section>
              )}

              {compileResult && (
                <PlanExecutionPanel
                  language={language}
                  draft={draft}
                  rows={rows}
                  experimentBlockId={experimentBlockId}
                  compileResult={compileResult}
                />
              )}

              <div className="d0-client-preview" aria-label={text(language, "Dettaglio dell’anteprima", "Preview details")}>
                <div className="d0-validation-list">
                  <AlertTriangle size={18} />
                  <div><strong>{text(language, "Anteprima: aiuta a compilare, non è il risultato", "Preview: helps you fill in, it is not the result")}</strong><p>{text(language, "Le tabelle qui sotto si aggiornano mentre scrivi. Non sostituiscono conteggi, domande e valutazioni del motore locale.", "The tables below update as you type. They do not replace the counts, questions and evaluations of the local engine.")}</p></div>
                </div>

              {previewDeterminability === "CONDITIONALLY_DETERMINATE" && (
                <section className="d0-result-section conditional-branches" aria-labelledby="d0-conditional-heading">
                  <div className="d0-subheading"><div><h3 id="d0-conditional-heading">{text(language, "Due esiti possibili", "Two possible outcomes")}</h3></div></div>
                  <p><strong>{text(language, "La domanda che decide:", "The deciding question:")}</strong> {text(language, `ogni unità (${draft.allocationLevel}) è stata assegnata a un livello di ${draft.factorName} in modo indipendente dalle altre?`, `was each unit (${draft.allocationLevel}) assigned to a level of ${draft.factorName} independently of the others?`)}</p>
                  <div className="field-grid">
                    <div className="d0-readonly-field"><span>{text(language, "Se confermato", "If confirmed")}</span><strong>{text(language, "Unità sperimentale", "Experimental unit")}: {text(language, LEVEL_LABEL[draft.allocationLevel]?.it ?? draft.allocationLevel, LEVEL_LABEL[draft.allocationLevel]?.en ?? draft.allocationLevel)}</strong><small>n({draft.levelA}) = {countUniqueAllocationUnits(rows, draft.levelA, draft.allocationLevel)}; n({draft.levelB}) = {countUniqueAllocationUnits(rows, draft.levelB, draft.allocationLevel)}</small></div>
                    <div className="d0-readonly-field"><span>{text(language, "Se non confermato", "If not confirmed")}</span><strong>{text(language, "Unità sperimentale e n non determinabili", "Experimental unit and n cannot be determined")}</strong><small>{text(language, "Individua e conta l’unità di livello superiore a cui hai davvero assegnato il trattamento.", "Find and count the higher-level unit you actually assigned the treatment to.")} <TechToken>EU = null; independent_n = null</TechToken></small></div>
                  </div>
                </section>
              )}

              <section className="d0-result-section" aria-labelledby="determinability-heading">
                <div className="d0-subheading"><div><h3 id="determinability-heading">{text(language, "Si possono ricavare unità sperimentale e n?", "Can the experimental unit and n be worked out?")}</h3></div><span className="d0-derived-label">{text(language, "Calcolato da N-Truth · non modificabile", "Computed by N-Truth · read only")}</span></div>
                <div className="d0-table-wrap"><table className="d0-state-table" aria-label={text(language, "Sette stati di determinabilità", "Seven determinability states")}><thead><tr><th>{text(language, "Stato", "State")}</th><th>{text(language, "Quando succede", "When it happens")}</th><th>{text(language, "Cosa ottieni", "What you get")}</th><th>{text(language, "Un solo n?", "A single n?")}</th></tr></thead><tbody>{STATE_COPY.map((item) => <tr key={item.state} className={item.state === determinability ? "active" : ""} aria-current={item.state === determinability ? "true" : undefined}><td><span className="state-marker" /> {TYPED_STATE_LABEL[item.state] ? text(language, TYPED_STATE_LABEL[item.state].it, TYPED_STATE_LABEL[item.state].en) : null} <code>{item.state}</code>{item.state === determinability && <small>{text(language, "Stato attuale", "Current state")}</small>}</td><td>{language === "it" ? item.conditionIt : item.conditionEn}</td><td>{language === "it" ? item.outputIt : item.outputEn}</td><td>{nCopy(item.singleN)}</td></tr>)}</tbody></table></div>
              </section>

              <section className="d0-result-section" aria-labelledby="lifecycle-heading">
                <div className="d0-subheading"><div><h3 id="lifecycle-heading">{text(language, "Conteggi per fase", "Counts by phase")}</h3></div><span className="d0-derived-label">{text(language, "«Non riportato» non vuol dire zero", "“Not reported” does not mean zero")}</span></div>
                <div className="d0-scope-band"><span><strong>{text(language, "Unità", "Unit")}</strong> {text(language, LEVEL_LABEL[draft.allocationLevel]?.it ?? draft.allocationLevel, LEVEL_LABEL[draft.allocationLevel]?.en ?? draft.allocationLevel)}</span><span><strong>{text(language, "Fattore", "Factor")}</strong> {factorId(draft.factorName)}</span><span><strong>{text(language, "Confronto", "Comparison")}</strong> {draft.levelA} vs {draft.levelB}</span><span><strong>Endpoint</strong> {draft.endpointId}</span><span><strong>Timepoint</strong> {rows[0]?.timepoint || text(language, "non noto", "unknown")}</span></div>
                <div className="d0-table-wrap"><table className="d0-count-table" aria-label={text(language, "Conteggi per fase", "Counts by phase")}><thead><tr><th>{text(language, "Fase", "Phase")}</th><th>{text(language, "Livello", "Level")}</th><th>{text(language, "Valore", "Value")}</th><th>{text(language, "Precisione", "Precision")}</th><th>{text(language, "Fonte", "Source")}</th></tr></thead><tbody>{counts.map((count) => <tr key={`${count.phase}-${count.group}`}><td>{PHASE_LABEL[count.phase] ? text(language, PHASE_LABEL[count.phase].it, PHASE_LABEL[count.phase].en) : null} <code>{count.phase}</code></td><td>{count.group}</td><td>{count.value ?? "—"}</td><td>{TYPED_STATE_LABEL[count.quantifier] ? <span className="plain-typed-label">{text(language, TYPED_STATE_LABEL[count.quantifier].it, TYPED_STATE_LABEL[count.quantifier].en)}</span> : null} <span className={`quantifier quantifier-${count.quantifier.toLocaleLowerCase()}`}>{count.quantifier}</span></td><td><button className="link-button" onClick={() => setSelectedEvidenceId(count.evidenceId)}>{count.sourceCell}</button></td></tr>)}</tbody></table></div>
                <p className="muted">{text(language, "Le fasi successive restano NOT_REPORTED («non riportato») finché non registri gli eventi passo per passo: lo stato attuale di una riga non viene letto come la sua storia completa.", "Later phases remain NOT_REPORTED until you record events step by step: a row's current status is not read as its full history.")}</p>
                <div className="d0-effective-n"><strong>{text(language, "n effettivo", "Effective n")} <TechToken>effective_n</TechToken></strong><span>{text(language, "Non calcolato", "Not calculated")} <TechToken>NOT_CALCULATED</TechToken></span><small>{text(language, "È una stima statistica separata: non sostituisce il numero di unità indipendenti (independent_n).", "A separate statistical estimate: it does not replace the number of independent units (independent_n).")}</small></div>
              </section>

              <PseudoreplicationRiskCard rows={rows} draft={draft} language={language} />

              <div className="d0-proof-grid">
                <section className="d0-result-section" aria-labelledby="proof-heading">
                  <div className="d0-subheading"><div><h3 id="proof-heading">{text(language, "Come si arriva al risultato", "How the result is reached")}</h3><TechToken>{`${D0_PREVIEW_RULE} · ${D0_RULESET_ID}@${D0_RULESET_VERSION}`}</TechToken></div><span className={`rule-outcome outcome-${previewDeterminability === "DETERMINATE" ? "fired" : "abstained"}`}><PlainTyped language={language} token={previewDeterminability === "DETERMINATE" ? "FIRED" : "ABSTAINED"} /></span></div>
                  <p className="d0-proof-warning">{text(language, "Spiegazione di supporto: il risultato che conta è quello del motore locale, e nemmeno quello è una validazione scientifica.", "Supporting explanation: the result that counts is the local engine's, and even that is not scientific validation.")}</p>
                  <div className="d0-premise-list">{proofPremises.map((premise) => <button key={premise.id} className={`d0-premise premise-${premise.status}`} onClick={() => setSelectedEvidenceId(premise.evidenceId)}><span>{premise.status === "satisfied" ? <Check size={14} /> : <AlertTriangle size={14} />}</span><span><strong className="d0-premise-label">{premise.label}</strong><code>{premise.expression}</code></span><Link2 size={14} /></button>)}</div>
                  <div className="d0-conclusion"><span>{text(language, "Conclusione provvisoria", "Provisional conclusion")}</span><strong>{previewDeterminability === "DETERMINATE" ? `${text(language, "Unità sperimentale candidata", "Candidate experimental unit")}: ${text(language, LEVEL_LABEL[draft.allocationLevel]?.it ?? draft.allocationLevel, LEVEL_LABEL[draft.allocationLevel]?.en ?? draft.allocationLevel)} · ${text(language, "n indipendenti", "independent n")}: ${draft.levelA} ${countUniqueAllocationUnits(rows, draft.levelA, draft.allocationLevel)}, ${draft.levelB} ${countUniqueAllocationUnits(rows, draft.levelB, draft.allocationLevel)}` : text(language, "Unità sperimentale e n non vengono indicati finché manca una condizione.", "The experimental unit and n are not given while a condition is missing.")}</strong>{previewDeterminability === "DETERMINATE" && <TechToken>{`EU = ${draft.allocationLevel}; independent_n(${draft.levelA}) = ${countUniqueAllocationUnits(rows, draft.levelA, draft.allocationLevel)}; independent_n(${draft.levelB}) = ${countUniqueAllocationUnits(rows, draft.levelB, draft.allocationLevel)}`}</TechToken>}<small>{text(language, "Valore provvisorio. L’indipendenza qui riguarda come hai assegnato il trattamento: non dimostra che le fonti biologiche siano indipendenti.", "Provisional value. Independence here concerns how you assigned the treatment: it does not show that the biological sources are independent.")}</small></div>
                </section>

                <section className="d0-result-section d0-evidence-view" aria-labelledby="d0-evidence-heading">
                  <div className="d0-subheading"><div><h3 id="d0-evidence-heading">{text(language, "Da dove viene il dato", "Where the value comes from")}</h3></div><FileText size={18} /></div>
                  <div className="source-locator"><Link2 size={14} /> {selectedEvidence.locator}</div>
                  <blockquote>{selectedEvidence.text}</blockquote>
                  <div className="d0-evidence-meta"><span>{selectedEvidence.evidenceType}</span><span>{selectedEvidence.origin}</span></div>
                  <div className="d0-evidence-index" aria-label={text(language, "Indice delle fonti", "Source index")}>{evidence.map((item) => <button key={item.id} className={item.id === selectedEvidence.id ? "active" : ""} onClick={() => setSelectedEvidenceId(item.id)}>{item.title}</button>)}</div>
                </section>
              </div>

              <section className="d0-result-section d0-methods" aria-labelledby="methods-d0-heading">
                <div className="d0-subheading"><div><h3 id="methods-d0-heading">{text(language, "Bozza del testo per i Metodi", "Draft text for the Methods section")}</h3></div><Table2 size={18} /></div>
                <blockquote>{text(language, `Nell’esperimento il fattore ${draft.factorName} ha due livelli: ${draft.levelA} e ${draft.levelB}. Il fattore è assegnato a livello di ${(LEVEL_LABEL[draft.allocationLevel]?.it ?? draft.allocationLevel).toLocaleLowerCase()} mediante: ${draft.independenceMechanism || "meccanismo non riportato"}. L'endpoint primario ${draft.endpointId} (${draft.endpointName}) è misurato sui pozzetti. Le conclusioni riguardano: ${draft.inferenceTarget}.`, `In the experiment, factor ${draft.factorName} has two levels: ${draft.levelA} and ${draft.levelB}. The factor is assigned at ${(LEVEL_LABEL[draft.allocationLevel]?.en ?? draft.allocationLevel).toLocaleLowerCase()} level through: ${draft.independenceMechanism || "mechanism not reported"}. Primary endpoint ${draft.endpointId} (${draft.endpointName}) is measured on wells. The conclusions concern: ${draft.inferenceTarget}.`)}</blockquote>
                <small>{text(language, "Bozza iniziale da controllare e allineare con quanto fatto davvero in laboratorio; non è un testo certificato.", "Initial draft to check and align with what was actually done in the lab; this is not certified text.")}</small>
              </section>
              </div>
            </div>
          )}

          <div className="d0-nav-actions">
            <button className="button secondary" onClick={goBack} disabled={currentStep === 0}>{text(language, "Indietro", "Back")}</button>
            {currentStep < STEPS.length - 1 && <button className="button primary" onClick={goNext}>{text(language, "Continua", "Continue")} <ChevronRight size={16} /></button>}
          </div>
        </div>

        <aside className="d0-profile-summary" aria-label={text(language, "Riepilogo del disegno", "Design summary")}>
          <div><h2>{text(language, "Riepilogo del disegno", "Design summary")}</h2></div>
          <dl>
            <div><dt>{text(language, "Fattore", "Factor")}</dt><dd>{draft.factorName || text(language, "Non riportato", "Not reported")}</dd></div>
            <div><dt>{text(language, "Confronto", "Comparison")}</dt><dd>{draft.levelA || "?"} vs {draft.levelB || "?"}</dd></div>
            <div><dt>{text(language, "Unità a cui assegni il trattamento", "Unit you assign the treatment to")}</dt><dd>{text(language, LEVEL_LABEL[draft.allocationLevel]?.it ?? draft.allocationLevel, LEVEL_LABEL[draft.allocationLevel]?.en ?? draft.allocationLevel)}</dd></div>
            <div><dt>{text(language, "Assegnazione indipendente", "Independent assignment")}</dt><dd>{text(language, LEVEL_LABEL[draft.independentlyAssigned]?.it ?? draft.independentlyAssigned, LEVEL_LABEL[draft.independentlyAssigned]?.en ?? draft.independentlyAssigned)}</dd></div>
            <div><dt>Endpoint</dt><dd>{draft.endpointId || text(language, "Non riportato", "Not reported")}</dd></div>
            <div><dt>{text(language, "Campioni", "Samples")}</dt><dd>{rows.length}</dd></div>
            <div><dt>{text(language, "Unità e n ricavabili?", "Unit and n workable?")}</dt><dd>{TYPED_STATE_LABEL[determinability] ? text(language, TYPED_STATE_LABEL[determinability].it, TYPED_STATE_LABEL[determinability].en) : null} <span className="d0-state-pill">{determinability}</span></dd></div>
            <div><dt>{text(language, "Da dove viene", "Comes from")}</dt><dd>{compileResult ? text(language, "Motore locale", "Local engine") : text(language, "Anteprima", "Preview")}</dd></div>
          </dl>
          <TechnicalDetails language={language}>
            <dl>
              <div><dt>experiment_block_id</dt><dd>{experimentBlockId}</dd></div>
              <div><dt>profile</dt><dd>Core Profile v0.1-D · prospective-first</dd></div>
              <div><dt>ruleset</dt><dd>{`${D0_RULESET_ID}@${D0_RULESET_VERSION}`}</dd></div>
              <div><dt>result_authority</dt><dd>{compileResult ? "canonical_api" : "client_preview"}</dd></div>
              <div><dt>independently_assigned</dt><dd>{draft.independentlyAssigned}</dd></div>
            </dl>
          </TechnicalDetails>
          <div className="d0-summary-note"><AlertTriangle size={16} /><p>{text(language, "Codici diversi aiutano a rintracciare i campioni ma non dimostrano l’indipendenza. Una dichiarazione degli autori, da sola, non basta a ricavare unità sperimentale e n.", "Different IDs help trace samples but do not show independence. An authors' statement alone is not enough to work out the experimental unit and n.")} <TechToken>AUTHOR_ASSERTION ↛ DETERMINATE</TechToken></p></div>
        </aside>
      </div>
    </section>
  );
}
