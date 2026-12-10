/** Client degli strumenti autonomi (potenza, piano in vivo, controllo articolo).
 *
 * I tipi rispecchiano i modelli Pydantic del motore locale:
 * - packages/ntruth/power/{simple,effect_sizes,justification,api_routes}.py
 * - packages/ntruth/prospective/in_vivo.py
 * - packages/ntruth/forensics/api_routes.py
 * I modelli usano extra="forbid": i payload omettono i campi non dichiarati
 * invece di mandarli vuoti.
 */

import { ApiError, request } from "./apiTransport";

export type ToolLanguage = "it" | "en";
export type Bilingual = { it: string; en: string };

// ---------------------------------------------------------------- Potenza

export type PowerFamily =
  | "T_ONE_SAMPLE"
  | "T_PAIRED"
  | "T_TWO_SAMPLE"
  | "Z_TWO_PROPORTIONS"
  | "ANOVA_ONEWAY"
  | "ANOVA_FACTORIAL"
  | "REGRESSION_OMNIBUS"
  | "REGRESSION_INCREASE"
  | "CHI2_GOF"
  | "CHI2_CONTINGENCY"
  | "BINOMIAL_EXACT"
  | "FISHER_OR_TWO_PROPORTIONS"
  | "MCNEMAR"
  | "LOGISTIC_WALD"
  | "POISSON_RATE"
  | "CORRELATION"
  | "ANCOVA"
  | "RM_ANOVA_WITHIN"
  | "RM_ANOVA_BETWEEN"
  | "RM_ANOVA_INTERACTION"
  | "WILCOXON_MANN_WHITNEY"
  | "WILCOXON_SIGNED_RANK"
  | "LOGRANK";

export type AnalysisMode = "A_PRIORI" | "POST_HOC" | "SENSITIVITY" | "COMPROMISE";
export type Tail = "ONE_SIDED" | "TWO_SIDED";
export type EffectSource = "DECLARED_SESOI" | "PILOT" | "LITERATURE" | "COHEN_CONVENTION";
export type EffectDirection = "INCREASE" | "DECREASE";
export type EndpointType = "CONTINUOUS" | "BINARY" | "COUNT" | "CATEGORICAL" | "TIME_TO_EVENT";
export type CorrelationMethod = "EXACT_R_DISTRIBUTION" | "FISHER_Z_APPROXIMATION";
export type ParentDistribution = "NORMAL" | "LOGISTIC" | "LAPLACE" | "MIN_ARE";

/** SimplePowerRequest: solo `family` e `treatment_assigned_independently` sono obbligatori. */
export type SimplePowerRequest = {
  family: PowerFamily;
  treatment_assigned_independently: boolean;
  mode?: AnalysisMode;
  tail?: Tail;
  alpha?: number;
  power?: number | null;
  effect?: number | null;
  effect_source?: EffectSource;
  /** 8–4000 caratteri; obbligatoria salvo convenzione di Cohen. */
  effect_rationale?: string;
  direction?: EffectDirection;
  p_baseline?: number;
  p_alternative?: number;
  rho0?: number;
  rho1?: number;
  correlation_method?: CorrelationMethod;
  n_groups_k?: number;
  n_predictors_p?: number;
  n_tested_q?: number;
  chi2_df?: number;
  n_covariates?: number;
  n_measurements_m?: number;
  rm_correlation?: number;
  nonsphericity_epsilon?: number;
  parent_distribution?: ParentDistribution;
  p_discordant?: number;
  base_rate?: number;
  exposure?: number;
  r2_other?: number;
  event_probability?: number;
  n_total?: number;
  n_per_group?: number[];
  allocation_ratio?: number;
  /** Frazione in [0, 1): 10% = 0.1. */
  dropout?: number;
  multiplicity_m?: number;
  q_ratio?: number;
  experimental_unit?: string;
  outcome_type?: EndpointType;
  question?: string;
  language?: ToolLanguage;
};

export type SimpleCurveRequest = SimplePowerRequest & {
  axis?: "SAMPLE_SIZE" | "EFFECT";
  n_start?: number;
  n_stop?: number;
  effect_start?: number;
  effect_stop?: number;
  points?: number;
};

export type BlockedReason = {
  code: string;
  message: Bilingual;
  missing_fields: string[];
};

export type PowerAssumption = { code: string; message: string; blocking: boolean };

export type SimpleSensitivityRow = {
  effect: number;
  power: number;
  n_total: number;
  n_per_group: number[];
  n_with_dropout: number;
};

export type PowerPlanCandidate = {
  plan_id: string;
  input_checksum: string;
  family: PowerFamily;
  method: string;
  tail: Tail;
  alpha_nominal: number;
  alpha_effective: number;
  target_power: number;
  required_per_group: number[];
  required_total_eu: number;
  required_total_with_dropout: number;
  achieved_power: number;
  eu_statement: string;
  strategy: string;
  scientific_validation_status: string;
};

export type SimplePowerResult = {
  ok: boolean;
  mode: AnalysisMode;
  family: PowerFamily;
  blocked?: BlockedReason | null;
  required_total_eu?: number | null;
  required_per_group: number[];
  required_total_with_dropout?: number | null;
  experimental_unit: string;
  achieved_power?: number | null;
  target_power?: number | null;
  effect?: number | null;
  effect_scale?: string | null;
  alternative_value?: number | null;
  alpha?: number | null;
  alpha_effective?: number | null;
  beta?: number | null;
  method?: string | null;
  noncentrality?: number | null;
  critical_value?: number | null;
  degrees_of_freedom: number[];
  actual_alpha?: number | null;
  required_events?: number | null;
  expected_events?: number | null;
  summary?: Bilingual | null;
  warnings: Bilingual[];
  assumptions: PowerAssumption[];
  sensitivity_table: SimpleSensitivityRow[];
  plan?: PowerPlanCandidate | null;
  mode_result?: Record<string, unknown> | null;
  request_digest: string;
  strategy: string;
  scientific_validation_status: string;
  input_mode: string;
};

export type PowerCalculateResponse = {
  required_total_eu: number | null;
  required_per_group: number[];
  required_total_with_dropout: number | null;
  power_result: SimplePowerResult;
  strategy: "HANDOFF_ONLY";
  input_mode: "HUMAN_DECLARED_SIMPLE";
};

export type CurvePoint = {
  x: number;
  n_total: number | null;
  n_per_group: number[];
  effect: number;
  power: number | null;
};

export type PowerCurve = {
  family: PowerFamily;
  axis: "SAMPLE_SIZE" | "EFFECT";
  x_label: string;
  tail: Tail;
  alpha: number;
  points: CurvePoint[];
  target_power?: number | null;
  strategy: string;
  scientific_validation_status: string;
};

export type SimpleCurveResult = {
  ok: boolean;
  blocked?: BlockedReason | null;
  curve?: PowerCurve | null;
  warnings: Bilingual[];
  request_digest: string;
  strategy: string;
  scientific_validation_status: string;
};

export type PowerCurveResponse = {
  power_curve: SimpleCurveResult;
  strategy: "HANDOFF_ONLY";
  input_mode: "HUMAN_DECLARED_SIMPLE";
};

export type EffectSizeKind =
  | "d_from_means"
  | "hedges_g"
  | "d_from_t"
  | "dz_from_paired_t"
  | "dz_from_differences"
  | "dz_from_d_and_r"
  | "f_from_means"
  | "f_from_eta2"
  | "f_from_partial_eta2"
  | "f2_from_r2"
  | "f2_from_r2_change"
  | "w_from_proportions"
  | "w_from_table"
  | "d_from_r"
  | "r_from_d"
  | "pilot_sd_upper"
  | "pilot_conservative_d"
  | "d_confidence_lower";

export type EffectSizeRequest = {
  kind: EffectSizeKind;
  mean1?: number;
  mean2?: number;
  sd1?: number;
  sd2?: number;
  sd?: number;
  n1?: number;
  n2?: number;
  n?: number;
  t?: number;
  d?: number;
  r?: number;
  mean_difference?: number;
  sd_difference?: number;
  raw_difference?: number;
  means?: number[];
  ns?: number[];
  eta_squared?: number;
  r_squared?: number;
  r_squared_full?: number;
  r_squared_reduced?: number;
  expected?: number[];
  null?: number[];
  table?: number[][];
  /** 0.5 ≤ confidence < 1. */
  confidence?: number;
};

export type EffectSizeResult = {
  value: number;
  /** Valore assoluto da usare nel piano. */
  planning_value: number;
  scale: string;
  method: string;
  formula: string;
  formula_name: Bilingual;
  warnings: Bilingual[];
  details: Record<string, number>;
};

export type EffectSizeResponse = {
  effect_size: EffectSizeResult;
  strategy: "HANDOFF_ONLY";
  input_mode: "HUMAN_DECLARED_SIMPLE";
};

export type PilotNote = {
  method: "BROWNE_SD_UPPER_LIMIT" | "D_CONFIDENCE_LOWER_LIMIT";
  original_value: number;
  planning_value: number;
  confidence: number;
  pilot_n?: number;
};

export type JustificationRequest = {
  request: SimplePowerRequest;
  question?: string;
  pilot?: PilotNote;
};

export type SampleSizeJustification = {
  markdown_it: string;
  markdown_en: string;
  text_it: string;
  text_en: string;
  references: string[];
  software: string;
  strategy: string;
  scientific_validation_status: string;
};

export type JustificationResponse = {
  justification: SampleSizeJustification;
  required_total_eu: number | null;
  required_total_with_dropout: number | null;
  strategy: "HANDOFF_ONLY";
  input_mode: "HUMAN_DECLARED_SIMPLE";
};

const postJson = <T>(url: string, payload: unknown) =>
  request<T>(url, { method: "POST", body: JSON.stringify(payload) });

export const powerCalculate = (payload: SimplePowerRequest) =>
  postJson<PowerCalculateResponse>("/v1/power/calculate", payload);

export const powerEffectSize = (payload: EffectSizeRequest) =>
  postJson<EffectSizeResponse>("/v1/power/effect-size", payload);

export const powerCurve = (payload: SimpleCurveRequest) =>
  postJson<PowerCurveResponse>("/v1/power/curve", payload);

export const powerJustification = (payload: JustificationRequest) =>
  postJson<JustificationResponse>("/v1/power/justification", payload);

// ---------------------------------------------------------------- In vivo

export type InVivoTemplateId = "animal_individual" | "dam_litter" | "cage_level";

/** PowerPlanInput (power/schema.py) nella forma minima usata dal collegamento. */
export type PowerPlanInputPayload = {
  query_id: string;
  factor_id: string;
  contrast_id: string;
  endpoint_id: string;
  endpoint_type: EndpointType;
  family: PowerFamily;
  tail: Tail;
  alpha: number;
  target_power: number;
  allocation_ratio: number;
  factor_role: "ASSIGNED_INTERVENTION";
  contrast_type: "ASSIGNED_INTERVENTION_EFFECT";
  assignment_event_id?: string;
  exposure_cluster?: string;
  experimental_unit_type: string;
  sesoi: {
    source: "DECLARED_SESOI" | "EXTERNAL_PILOT" | "PUBLISHED_ESTIMATE" | "CONVENTIONAL_COHEN";
    value: number;
    effect_scale: string;
    endpoint_id: string;
    contrast_id: string;
    rationale: string;
  };
  dropout_rate: number;
  multiplicity_m: number;
  repeated_measures: boolean;
  cohen_d?: number;
  cohen_f?: number;
  cohen_f2?: number;
  cohen_w?: number;
  n_groups_k?: number;
  n_predictors_p?: number;
  n_tested_q?: number;
  chi2_df?: number;
  n_covariates?: number;
  n_measurements_m?: number;
  rm_correlation?: number;
};

export type InVivoPlanRequest = {
  template_id: InVivoTemplateId;
  title: string;
  species_strain?: string;
  factor_id: string;
  factor_levels: string[];
  endpoint_id: string;
  timepoint_id: string;
  allocation_units_per_level: number;
  pups_per_litter?: number;
  animals_per_cage?: number;
  cohort_ids: string[];
  sexes: Array<"F" | "M">;
  block_by: Array<"cohort" | "sex">;
  seed?: number | string;
  blinding?: string;
  power_plan?: PowerPlanInputPayload;
  language: ToolLanguage;
};

export type InVivoDeclaredUnits = {
  template_id: InVivoTemplateId;
  status: "DECLARED_NOT_DERIVED";
  status_label_en: string;
  status_label_it: string;
  allocation_unit: string;
  application_unit: string;
  exposure_unit: string | null;
  measured_on_unit: string;
  housing_unit: string | null;
  nesting_en: string;
  nesting_it: string;
  scientific_validation_status: string;
};

export type InVivoRandomisationEntry = {
  sequence: number;
  allocation_unit_id: string;
  stratum: string;
  cohort_id: string | null;
  sex: "F" | "M" | null;
  factor_level: string;
};

export type InVivoRandomisation = {
  list_id: string;
  /** Intero a 63 bit: arriva come stringa per non perdere cifre (vedi planInVivo). */
  seed: string;
  seed_source: "researcher" | "secrets.randbits(63)";
  algorithm: string;
  algorithm_description: string;
  rng: string;
  python_version: string;
  allocation_unit: string;
  blocked_by: string[];
  entries: InVivoRandomisationEntry[];
  scientific_validation_status: string;
};

export type InVivoPowerLink = {
  kind: "power_plan" | "subsampling";
  status: "LINKED" | "BLOCKED";
  candidate_only: boolean;
  plan_id: string | null;
  counted_unit: string | null;
  required_per_group: number[];
  blocked_code: string | null;
  blocked_message: string | null;
  result: Record<string, unknown> | null;
  strategy: string;
  scientific_validation_status: string;
};

export type InVivoWarning = { code: string; message_en: string; message_it: string };

export type InVivoPlanResult = {
  contract: "NTRUTH_IN_VIVO_PLANNING_AID";
  contract_version: string;
  plan_id: string;
  template_id: InVivoTemplateId;
  title: string;
  language: ToolLanguage;
  declared_units: InVivoDeclaredUnits;
  sample_sheet_columns: string[];
  sample_sheet_csv: string;
  randomisation: InVivoRandomisation;
  methods_draft: string;
  methods_withheld: string[];
  power_link: InVivoPowerLink | null;
  warnings: InVivoWarning[];
  derivation_lane_status: "NOT_SUPPORTED_FOR_IN_VIVO_PROFILES";
  derivation_lane_statement_en: string;
  derivation_lane_statement_it: string;
  scientific_validation_status: string;
  strategy: string;
  prohibited_outputs: string[];
};

/** JSON.parse perde le cifre oltre 2^53: il seed (fino a 2^63) va letto come testo. */
export function preserveSeedDigits(raw: string): string {
  return raw.replace(/("seed"\s*:\s*)(-?\d+)/g, '$1"$2"');
}

export async function planInVivo(payload: InVivoPlanRequest): Promise<InVivoPlanResult> {
  // Il seed dichiarato viaggia come numero JSON intatto anche oltre 2^53.
  const { seed, ...rest } = payload;
  let body = JSON.stringify(rest);
  if (seed !== undefined && /^\d+$/.test(String(seed))) {
    body = `${body.slice(0, -1)},"seed":${String(seed)}}`;
  }
  const response = await fetch("/v1/prospective/in-vivo/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body,
  });
  const text = await response.text();
  let parsed: unknown = null;
  try {
    parsed = JSON.parse(response.ok ? preserveSeedDigits(text) : text);
  } catch {
    parsed = null;
  }
  if (!response.ok) {
    const detail = (parsed as { detail?: unknown } | null)?.detail;
    throw new ApiError(
      typeof detail === "string" ? detail : `Richiesta fallita (${response.status})`,
      response.status,
      detail,
    );
  }
  return parsed as InVivoPlanResult;
}

// ---------------------------------------------------------------- Articolo

export type ForensicsVerdict = "CONSISTENT" | "INCONSISTENT" | "NOT_VERIFIABLE";
export type ForensicsSource = "body" | "caption" | "table" | "table_text";

/** ``ntruth.forensics.document.Location.to_dict``: ``paragraph`` e ``row`` partono da 0, ``table`` e ``column`` sono nomi. */
export type ForensicsLocation = {
  source: ForensicsSource;
  section?: string | null;
  section_role?: string | null;
  paragraph?: number | null;
  table?: string | null;
  page?: number | null;
  row?: number | null;
  column?: string | null;
  label?: string | null;
};

export type StatisticFinding = {
  verdict: ForensicsVerdict;
  status: string;
  conclusion_changes: boolean;
  kind: string;
  statistic: number | null;
  df1: number | null;
  df2: number | null;
  p_relation: string | null;
  p_value: number | null;
  raw: string;
  computed_p: number | null;
  computed_range: [number, number] | null;
  one_tailed_considered: boolean;
  implied_n: number[];
  note: string | null;
  origin: string | null;
  origin_note: string | null;
  location: ForensicsLocation;
};

export type DescriptiveFinding = {
  check: "grim" | "percentage" | "summary_statistics";
  verdict: ForensicsVerdict | "NOT_APPLICABLE";
  arithmetic: string[];
  message_it: string;
  message_en: string;
  flags: string[];
  details: Record<string, unknown>;
  location: ForensicsLocation;
  excerpt: string | null;
  context: string[];
};

export type ArriveStatus = "FOUND" | "UNCLEAR" | "NOT_FOUND";

export type ArriveQuote = {
  text: string;
  aspect?: string | null;
  section?: string | null;
  section_role?: string | null;
  paragraph?: number | null;
  source?: string | null;
};

export type ArriveItem = {
  number: number;
  key: string;
  title_it: string;
  title_en: string;
  status: ArriveStatus;
  aspects_found: string[];
  aspects_missing: string[];
  quotes: ArriveQuote[];
  note_it: string;
  note_en: string;
};

export type ArriveReport = {
  kind: string;
  disclaimer_it: string;
  disclaimer_en: string;
  reference: string;
  scientific_validation_status: string;
  crosswalk_status: string;
  compliance_verdict: null;
  counts: Record<ArriveStatus, number>;
  items: ArriveItem[];
  conformity_statements: ArriveQuote[];
};

export type DocumentForensics = {
  source: string;
  parser: string;
  parser_status: string;
  options: Record<string, unknown>;
  counts: {
    statistics_total: number;
    statistics_by_source: Record<string, Record<string, number>>;
    statistics_conclusion_changes: number;
    descriptives_by_check: Record<string, unknown>;
    read_warnings: number;
    arrive: Record<ArriveStatus, number> | null;
  };
  statistics: StatisticFinding[];
  descriptives: DescriptiveFinding[];
  read_warnings: unknown[];
  parser_warnings: unknown[];
  arrive: ArriveReport | null;
  wording_policy: string | null;
  safety_warnings: unknown[];
};

export type DocumentForensicsResponse = {
  document_forensics: DocumentForensics;
  input_mode: "UPLOAD" | "LOCAL_PATH";
  scientific_validation_status: "not_performed";
  wording: unknown;
};

export type PaperCheckOptions = {
  tables: boolean;
  integer_data: boolean;
  /** 2–100000, solo se dichiarato. */
  n_per_group?: number;
  arrive: boolean;
};

export const PAPER_CHECK_ACCEPT = ".pdf,.docx,.md,.txt";

/** Tetto del corpo di upload (``ntruth.ingest.safety.MAX_FILE_BYTES``). */
export const PAPER_CHECK_MAX_BYTES = 64 * 1024 * 1024;

/** ``detail`` degli HTTPException di ``ntruth.forensics.api_routes``: solo ``message`` (in italiano). */
export type ForensicsErrorCode =
  | "forensics_input_rejected"
  | "forensics_document_unreadable"
  | "forensics_source_missing"
  | "forensics_unsupported_format"
  | "forensics_invalid_options"
  | "forensics_payload_too_large"
  | "forensics_empty_upload"
  | "forensics_unreadable_number";

export type ForensicsErrorDetail = {
  code: ForensicsErrorCode | string;
  message?: string;
  max_body_bytes?: number;
};

/** Upload a corpo grezzo (application/octet-stream), opzioni in query string. */
export function checkPaperUpload(file: Blob & { name: string }, options: PaperCheckOptions) {
  const params = new URLSearchParams({
    filename: file.name,
    tables: String(options.tables),
    integer_data: String(options.integer_data),
    arrive: String(options.arrive),
  });
  if (options.n_per_group !== undefined) params.set("n_per_group", String(options.n_per_group));
  return request<DocumentForensicsResponse>(`/v1/forensics/document/upload?${params.toString()}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
}

// ---------------------------------------------------------------- Errori

export type ToolError = {
  /** Frase semplice per l'utente, nella lingua dell'interfaccia. */
  message: string;
  code?: string;
  missingFields: string[];
  /** Testo tecnico per "Dettagli tecnici". */
  technical?: string;
  /** Vero per i blocchi dei gate scientifici (HTTP 409). */
  gate: boolean;
};

type DetailItem = {
  type?: string;
  loc?: unknown[];
  msg?: string;
  ctx?: { message_it?: string; message_en?: string };
};

/** Legge le tre forme di errore del motore: oggetto con message_it/en, lista
 * di validazione con ctx.message_it/en, lista Pydantic senza ctx. */
export function toolError(error: unknown, language: ToolLanguage): ToolError {
  const it = language === "it";
  if (!(error instanceof ApiError)) {
    return {
      message: it
        ? "Il motore locale non risponde. Avvialo e riprova."
        : "The local engine is not responding. Start it and try again.",
      technical: error instanceof Error ? error.message : undefined,
      missingFields: [],
      gate: false,
    };
  }
  const detail = error.detail;
  const gate = error.status === 409;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const record = detail as {
      code?: string;
      message_it?: string;
      message_en?: string;
      missing_fields?: string[];
    };
    const message = it ? record.message_it : record.message_en;
    return {
      message: message ?? error.message,
      code: record.code,
      missingFields: record.missing_fields ?? [],
      technical: `HTTP ${error.status}${record.code ? ` · ${record.code}` : ""}`,
      gate,
    };
  }
  if (Array.isArray(detail)) {
    const items = detail as DetailItem[];
    const plain = items
      .map((item) => (it ? item.ctx?.message_it : item.ctx?.message_en))
      .filter((value): value is string => Boolean(value));
    const technical = items
      .map((item) => `${(item.loc ?? []).join(".")}: ${item.msg ?? item.type ?? ""}`)
      .join("\n");
    const fields = items
      .map((item) => item.loc?.[item.loc.length - 1])
      .filter((value): value is string => typeof value === "string");
    return {
      message:
        plain.length > 0
          ? plain.join(" ")
          : it
            ? "Alcuni campi non sono validi. Controlla i valori inseriti."
            : "Some fields are not valid. Check the values you entered.",
      code: items.find((item) => item.ctx?.message_it)?.type ?? items[0]?.type,
      missingFields: fields,
      technical: `HTTP ${error.status}\n${technical}`,
      gate,
    };
  }
  return {
    message: typeof detail === "string" ? detail : error.message,
    missingFields: [],
    technical: `HTTP ${error.status}`,
    gate,
  };
}

/** Numero da un campo di testo: accetta la virgola decimale italiana. */
export function parseDecimal(value: string): number | undefined {
  const cleaned = value.trim().replace(/\s/g, "").replace(",", ".");
  if (cleaned === "") return undefined;
  const parsed = Number(cleaned);
  return Number.isFinite(parsed) ? parsed : undefined;
}

export function parseInteger(value: string): number | undefined {
  const parsed = parseDecimal(value);
  return parsed !== undefined && Number.isInteger(parsed) ? parsed : undefined;
}

/** Salva un testo come file sul computer (nessuna rete). */
export function downloadText(filename: string, text: string, type = "text/plain") {
  const blob = new Blob([text], { type: `${type};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
