import { Check, Info, LoaderCircle } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useState } from "react";

import type {
  CountQuantifier,
  CountRecord,
  EvidenceSpan,
  ExclusionRecord,
  ExperimentBlock,
} from "./types";
import { type Copy, pick, TechToken } from "./plainLanguage";

export type CorrectionPatch = Array<Record<string, unknown>>;

type Reason = "typo" | "parser_error" | "model_error" | "source_missing" | "domain_judgement" | "other";

const QUANTIFIERS: CountQuantifier[] = [
  "EXACT",
  "APPROXIMATE",
  "LOWER_BOUND",
  "UPPER_BOUND",
  "RANGE",
  "UNKNOWN",
  "NOT_REPORTED",
];

const COUNT_KINDS: CountRecord["kind"][] = [
  "planned_n",
  "allocated_n",
  "treated_n",
  "observed_n",
  "excluded_n",
  "analysed_n",
  "declared_n",
  "observational_n",
  "analytical_n",
  "independent_n",
  "biological_source_count",
  "effective_n",
];

const PHASES: ExclusionRecord["phase"][] = [
  "pre_allocation",
  "post_allocation",
  "post_treatment",
  "post_measurement",
  "post_outcome",
  "unknown",
];

const LIFECYCLES = ["planned", "allocated", "treated", "observed", "excluded", "analysed"] as const;

// Etichette semplici (ADR-0020): il valore tipato resta accanto, mai sostituito.
const COUNT_KIND_LABEL: Record<string, Copy> = {
  planned_n: { it: "Pianificati", en: "Planned" },
  allocated_n: { it: "Assegnati", en: "Allocated" },
  treated_n: { it: "Trattati", en: "Treated" },
  observed_n: { it: "Osservati", en: "Observed" },
  excluded_n: { it: "Esclusi", en: "Excluded" },
  analysed_n: { it: "Analizzati", en: "Analysed" },
  declared_n: { it: "Dichiarati nel testo", en: "Stated in the text" },
  observational_n: { it: "Osservazioni (righe di dati)", en: "Observations (data rows)" },
  analytical_n: { it: "n usato nei calcoli statistici", en: "n used in the statistics" },
  independent_n: { it: "n indipendente", en: "Independent n" },
  biological_source_count: { it: "Fonti biologiche (animali, donatori…)", en: "Biological sources (animals, donors…)" },
  effective_n: { it: "n effettivo (solo diagnostico)", en: "Effective n (diagnostic only)" },
};

const QUANTIFIER_LABEL: Record<string, Copy> = {
  EXACT: { it: "Esatto", en: "Exact" },
  APPROXIMATE: { it: "Circa", en: "Approximately" },
  LOWER_BOUND: { it: "Almeno", en: "At least" },
  UPPER_BOUND: { it: "Al massimo", en: "At most" },
  RANGE: { it: "Intervallo", en: "Range" },
  UNKNOWN: { it: "Non noto", en: "Unknown" },
  NOT_REPORTED: { it: "Non riportato", en: "Not reported" },
};

const LIFECYCLE_LABEL: Record<string, Copy> = {
  planned: { it: "Pianificati", en: "Planned" },
  allocated: { it: "Assegnati", en: "Allocated" },
  treated: { it: "Trattati", en: "Treated" },
  observed: { it: "Osservati", en: "Observed" },
  excluded: { it: "Esclusi", en: "Excluded" },
  analysed: { it: "Analizzati", en: "Analysed" },
};

const PHASE_LABEL: Record<string, Copy> = {
  pre_allocation: { it: "Prima dell’assegnazione", en: "Before allocation" },
  post_allocation: { it: "Dopo l’assegnazione", en: "After allocation" },
  post_treatment: { it: "Dopo il trattamento", en: "After treatment" },
  post_measurement: { it: "Dopo la misura", en: "After measurement" },
  post_outcome: { it: "Dopo aver visto il risultato", en: "After seeing the outcome" },
  unknown: { it: "Non noto", en: "Unknown" },
};

const TRI_STATE_LABEL: Record<string, Copy> = {
  TRUE: { it: "Sì", en: "Yes" },
  FALSE: { it: "No", en: "No" },
  UNKNOWN: { it: "Non noto", en: "Unknown" },
};

const SCOPE_FIELD_LABEL: Record<"group_or_level" | "timepoint" | "population" | "condition", Copy> = {
  group_or_level: { it: "Gruppo o livello", en: "Group or level" },
  timepoint: { it: "Timepoint", en: "Timepoint" },
  population: { it: "Popolazione", en: "Population" },
  condition: { it: "Condizione", en: "Condition" },
};

const EXCLUSION_FIELD_LABEL: Record<"group" | "author_role" | "reason" | "impact", Copy> = {
  group: { it: "Gruppo", en: "Group" },
  author_role: { it: "Chi ha deciso l’esclusione", en: "Who decided the exclusion" },
  reason: { it: "Motivo dell’esclusione", en: "Reason for the exclusion" },
  impact: { it: "Effetto sul risultato", en: "Effect on the result" },
};

function clone<T>(value: T): T {
  return structuredClone(value);
}

function numberOrNull(value: string): number | null {
  return value.trim() === "" ? null : Number(value);
}

function normalizedQuantifier(record: CountRecord, quantifier: CountQuantifier): CountRecord {
  if (quantifier === "RANGE") {
    return {
      ...record,
      quantifier,
      value: null,
      lower_bound: record.lower_bound ?? null,
      upper_bound: record.upper_bound ?? null,
    };
  }
  if (["EXACT", "APPROXIMATE", "LOWER_BOUND", "UPPER_BOUND"].includes(quantifier)) {
    return {
      ...record,
      quantifier,
      value: record.value ?? null,
      lower_bound: null,
      upper_bound: null,
    };
  }
  return { ...record, quantifier, value: null, lower_bound: null, upper_bound: null };
}

function isValidCountNumber(value: number | null | undefined, allowFraction: boolean): boolean {
  return (
    value !== null &&
    value !== undefined &&
    Number.isFinite(value) &&
    value >= 0 &&
    (allowFraction || Number.isInteger(value))
  );
}

function countDraftIsValid(record: CountRecord): boolean {
  const allowFraction = record.kind === "effective_n";
  if (record.quantifier === "RANGE") {
    return (
      isValidCountNumber(record.lower_bound, allowFraction) &&
      isValidCountNumber(record.upper_bound, allowFraction) &&
      (record.lower_bound as number) <= (record.upper_bound as number) &&
      record.value === null
    );
  }
  if (["EXACT", "APPROXIMATE", "LOWER_BOUND", "UPPER_BOUND"].includes(record.quantifier)) {
    return (
      isValidCountNumber(record.value, allowFraction) &&
      record.lower_bound === null &&
      record.upper_bound === null
    );
  }
  return record.value === null && record.lower_bound === null && record.upper_bound === null;
}

function updateScope(
  record: CountRecord,
  field: keyof CountRecord["scope"],
  rawValue: string,
): CountRecord {
  if (field === "unknown_reasons") return record;
  const value = rawValue.trim() || null;
  const unknownReasons = { ...record.scope.unknown_reasons };
  const decisive = ["unit_type", "factor_id", "contrast_id", "group_or_level", "endpoint_id", "timepoint", "lifecycle"];
  if (decisive.includes(field)) {
    if (value === null) unknownReasons[field] = "not reported after human review";
    else delete unknownReasons[field];
  }
  return {
    ...record,
    scope: { ...record.scope, [field]: value, unknown_reasons: unknownReasons },
  };
}

function updateExclusion(
  record: ExclusionRecord,
  field: "endpoint_id" | "group" | "author_role" | "reason" | "impact",
  rawValue: string,
): ExclusionRecord {
  const value = rawValue.trim() || null;
  const unknownReasons = { ...record.unknown_reasons };
  if (value === null) unknownReasons[field] = "not reported after human review";
  else delete unknownReasons[field];
  return { ...record, [field]: value, unknown_reasons: unknownReasons };
}

function updateExclusionState(
  record: ExclusionRecord,
  field: "phase" | "prespecified",
  value: ExclusionRecord[typeof field],
): ExclusionRecord {
  const unknownReasons = { ...record.unknown_reasons };
  const isUnknown = value === "unknown" || value === "UNKNOWN";
  if (isUnknown) unknownReasons[field] = "not reported after human review";
  else delete unknownReasons[field];
  return { ...record, [field]: value, unknown_reasons: unknownReasons };
}

function ReasonFields({
  language,
  reason,
  rationale,
  onReason,
  onRationale,
}: {
  language: "it" | "en";
  reason: Reason;
  rationale: string;
  onReason: (value: Reason) => void;
  onRationale: (value: string) => void;
}) {
  return (
    <>
      <label className="field-label">
        {language === "it" ? "Perché correggi" : "Why you are correcting"}
        <select value={reason} onChange={(event) => onReason(event.target.value as Reason)}>
          <option value="typo">{language === "it" ? "Refuso nella fonte" : "Source typo"}</option>
          <option value="parser_error">{language === "it" ? "Errore nella lettura del file" : "File reading error"}</option>
          <option value="model_error">{language === "it" ? "Errore dell’estrazione automatica" : "Automatic extraction error"}</option>
          <option value="source_missing">{language === "it" ? "Fonte incompleta" : "Incomplete source"}</option>
          <option value="domain_judgement">{language === "it" ? "Valutazione da esperto" : "Expert judgement"}</option>
          <option value="other">{language === "it" ? "Altro" : "Other"}</option>
        </select>
      </label>
      <label className="field-label">
        {language === "it" ? "Spiegazione" : "Explanation"}
        <textarea
          value={rationale}
          onChange={(event) => onRationale(event.target.value)}
          placeholder={language === "it" ? "Cita la fonte o spiega il giudizio (minimo 8 caratteri)." : "Cite the source or explain the judgement (minimum 8 characters)."}
          rows={3}
        />
      </label>
    </>
  );
}

export function CanonicalCorrectionForm({
  block,
  evidence,
  language,
  isDemo,
  onApply,
}: {
  block: ExperimentBlock;
  evidence?: EvidenceSpan;
  language: "it" | "en";
  isDemo: boolean;
  onApply: (patch: CorrectionPatch, rationale: string, reason: string) => Promise<void> | void;
}) {
  const hasCounts = block.count_records.length > 0;
  const hasExclusions = block.exclusion_records.length > 0;
  const [target, setTarget] = useState<"count" | "exclusion">(hasCounts ? "count" : "exclusion");
  const [countIndex, setCountIndex] = useState(0);
  const [exclusionIndex, setExclusionIndex] = useState(0);
  const [countDraft, setCountDraft] = useState<CountRecord | undefined>();
  const [exclusionDraft, setExclusionDraft] = useState<ExclusionRecord | undefined>();
  const [reason, setReason] = useState<Reason>("domain_judgement");
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (hasCounts) setCountDraft(clone(block.count_records[countIndex] ?? block.count_records[0]));
  }, [block.id, block.count_records, countIndex, hasCounts]);
  useEffect(() => {
    if (hasExclusions) setExclusionDraft(clone(block.exclusion_records[exclusionIndex] ?? block.exclusion_records[0]));
  }, [block.id, block.exclusion_records, exclusionIndex, hasExclusions]);
  useEffect(() => {
    setTarget(hasCounts ? "count" : "exclusion");
    setCountIndex(0);
    setExclusionIndex(0);
  }, [block.id, hasCounts]);

  const original = target === "count" ? block.count_records[countIndex] : block.exclusion_records[exclusionIndex];
  const draft = target === "count" ? countDraft : exclusionDraft;
  const changed = useMemo(() => JSON.stringify(original) !== JSON.stringify(draft), [draft, original]);
  const draftValid = target !== "count" || (countDraft !== undefined && countDraftIsValid(countDraft));
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!draft || !changed || !draftValid || rationale.trim().length < 8) return;
    setBusy(true);
    try {
      await onApply(
        [{ op: "replace", path: `/${target === "count" ? "count_records" : "exclusion_records"}/${target === "count" ? countIndex : exclusionIndex}`, value: draft }],
        rationale.trim(),
        reason,
      );
      setRationale("");
    } finally {
      setBusy(false);
    }
  };

  const L = (it: string, en: string) => (language === "it" ? it : en);
  const opt = (labels: Record<string, Copy>, token: string) => {
    const copy = labels[token];
    return copy ? `${pick(language, copy)} · ${token}` : token;
  };

  return (
    <form onSubmit={submit} className="correction-form canonical-correction-form">
      {hasCounts && hasExclusions && (
        <label className="field-label">
          {L("Cosa vuoi correggere", "What to correct")}
          <select aria-label={L("Cosa vuoi correggere", "What to correct")} value={target} onChange={(event) => setTarget(event.target.value as "count" | "exclusion")}>
            <option value="count">{L("Un conteggio (n per fase)", "A count (n by stage)")} · CountRecord</option>
            <option value="exclusion">{L("Un’esclusione o una perdita", "An exclusion or loss")} · ExclusionRecord</option>
          </select>
        </label>
      )}

      {target === "count" && countDraft && (
        <div className="canonical-fields">
          <label className="field-label">
            <span>{L("Conteggio da correggere", "Count to correct")} <TechToken>CountRecord</TechToken></span>
            <select aria-label={L("Conteggio da correggere", "Count to correct")} value={countIndex} onChange={(event) => setCountIndex(Number(event.target.value))}>
              {block.count_records.map((record, index) => <option key={record.count_id} value={index}>{opt(COUNT_KIND_LABEL, record.kind)} · {record.count_id}</option>)}
            </select>
          </label>
          <div className="field-grid">
            <label className="field-label"><span>{L("Tipo di conteggio", "Count type")} <TechToken>kind</TechToken></span>
              <select aria-label={L("Tipo di conteggio", "Count type")} value={countDraft.kind} onChange={(event) => {
                const kind = event.target.value as CountRecord["kind"];
                setCountDraft({ ...countDraft, kind, diagnostic_only: kind === "effective_n" });
              }}>
                {COUNT_KINDS.map((kind) => <option key={kind} value={kind}>{opt(COUNT_KIND_LABEL, kind)}</option>)}
              </select>
            </label>
            <label className="field-label"><span>{L("Tipo di valore", "Kind of value")} <TechToken>quantifier</TechToken></span>
              <select aria-label={L("Tipo di valore", "Kind of value")} value={countDraft.quantifier} onChange={(event) => setCountDraft(normalizedQuantifier(countDraft, event.target.value as CountQuantifier))}>
                {QUANTIFIERS.map((quantifier) => <option key={quantifier} value={quantifier}>{opt(QUANTIFIER_LABEL, quantifier)}</option>)}
              </select>
            </label>
            {countDraft.quantifier === "RANGE" ? <>
              <label className="field-label">{L("Minimo", "Minimum")}<input aria-label={L("Minimo", "Minimum")} type="number" min="0" step={countDraft.kind === "effective_n" ? "any" : "1"} value={countDraft.lower_bound ?? ""} onChange={(event) => setCountDraft({ ...countDraft, lower_bound: numberOrNull(event.target.value) })} /></label>
              <label className="field-label">{L("Massimo", "Maximum")}<input aria-label={L("Massimo", "Maximum")} type="number" min="0" step={countDraft.kind === "effective_n" ? "any" : "1"} value={countDraft.upper_bound ?? ""} onChange={(event) => setCountDraft({ ...countDraft, upper_bound: numberOrNull(event.target.value) })} /></label>
            </> : ["EXACT", "APPROXIMATE", "LOWER_BOUND", "UPPER_BOUND"].includes(countDraft.quantifier) && (
              <label className="field-label">{L("Valore", "Value")}<input aria-label={L("Valore", "Value")} type="number" min="0" step={countDraft.kind === "effective_n" ? "any" : "1"} value={countDraft.value ?? ""} onChange={(event) => setCountDraft({ ...countDraft, value: numberOrNull(event.target.value) })} /></label>
            )}
          </div>
          {!draftValid && (
            <p role="alert" className="field-error">
              {language === "it"
                ? "Inserisci esplicitamente un conteggio valido; N-Truth non presume zero."
                : "Enter a valid count explicitly; N-Truth never assumes zero."}
            </p>
          )}
          <fieldset>
            <legend>{L("A cosa si riferisce il conteggio", "What the count refers to")}</legend>
            <div className="field-grid">
              <label className="field-label">{L("Tipo di unità", "Unit type")}<input aria-label={L("Tipo di unità", "Unit type")} value={countDraft.scope.unit_type ?? ""} onChange={(event) => setCountDraft(updateScope(countDraft, "unit_type", event.target.value))} /></label>
              <label className="field-label">{L("Fase", "Stage")}<select aria-label={L("Fase", "Stage")} value={countDraft.scope.lifecycle ?? ""} onChange={(event) => setCountDraft(updateScope(countDraft, "lifecycle", event.target.value))}><option value="">—</option>{LIFECYCLES.map((value) => <option key={value} value={value}>{opt(LIFECYCLE_LABEL, value)}</option>)}</select></label>
              <label className="field-label">{L("Fattore", "Factor")}<select aria-label={L("Fattore", "Factor")} value={countDraft.scope.factor_id ?? ""} onChange={(event) => setCountDraft(updateScope(countDraft, "factor_id", event.target.value))}><option value="">—</option>{block.factors.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
              <label className="field-label">{L("Confronto", "Comparison")}<select aria-label={L("Confronto", "Comparison")} value={countDraft.scope.contrast_id ?? ""} onChange={(event) => setCountDraft(updateScope(countDraft, "contrast_id", event.target.value))}><option value="">—</option>{block.contrasts.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
              <label className="field-label">Endpoint<select aria-label="Endpoint" value={countDraft.scope.endpoint_id ?? ""} onChange={(event) => setCountDraft(updateScope(countDraft, "endpoint_id", event.target.value))}><option value="">—</option>{block.endpoints.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
              {(["group_or_level", "timepoint", "population", "condition"] as const).map((field) => <label className="field-label" key={field}>{pick(language, SCOPE_FIELD_LABEL[field])}<input aria-label={pick(language, SCOPE_FIELD_LABEL[field])} value={countDraft.scope[field] ?? ""} onChange={(event) => setCountDraft(updateScope(countDraft, field, event.target.value))} /></label>)}
            </div>
          </fieldset>
          <p className="muted">
            {countDraft.diagnostic_only
              ? L("Solo diagnostico: non conta repliche indipendenti", "Diagnostic only: does not count independent replicates")
              : L("Conteggio di unità reali", "Count of real units")}
            {" · "}{L("Fonte", "Source")} <TechToken>{countDraft.evidence_ids.join(", ") || "—"}</TechToken>
          </p>
        </div>
      )}

      {target === "exclusion" && exclusionDraft && (
        <div className="canonical-fields">
          <label className="field-label"><span>{L("Esclusione da correggere", "Exclusion to correct")} <TechToken>ExclusionRecord</TechToken></span>
            <select aria-label={L("Esclusione da correggere", "Exclusion to correct")} value={exclusionIndex} onChange={(event) => setExclusionIndex(Number(event.target.value))}>
              {block.exclusion_records.map((record, index) => <option key={record.id} value={index}>{record.unit_type} · {record.id}</option>)}
            </select>
          </label>
          <div className="field-grid">
            <label className="field-label">{L("Tipo di unità", "Unit type")}<input aria-label={L("Tipo di unità", "Unit type")} value={exclusionDraft.unit_type} onChange={(event) => setExclusionDraft({ ...exclusionDraft, unit_type: event.target.value })} /></label>
            <label className="field-label">{L("Quando è avvenuta", "When it happened")}<select aria-label={L("Quando è avvenuta", "When it happened")} value={exclusionDraft.phase} onChange={(event) => setExclusionDraft(updateExclusionState(exclusionDraft, "phase", event.target.value as ExclusionRecord["phase"]))}>{PHASES.map((phase) => <option key={phase} value={phase}>{opt(PHASE_LABEL, phase)}</option>)}</select></label>
            <label className="field-label">{L("Regola decisa prima dell’esperimento?", "Rule set before the experiment?")}<select aria-label={L("Regola decisa prima dell’esperimento?", "Rule set before the experiment?")} value={exclusionDraft.prespecified} onChange={(event) => setExclusionDraft(updateExclusionState(exclusionDraft, "prespecified", event.target.value as ExclusionRecord["prespecified"]))}>{["TRUE", "FALSE", "UNKNOWN"].map((value) => <option key={value} value={value}>{opt(TRI_STATE_LABEL, value)}</option>)}</select></label>
            <label className="field-label">Endpoint<select aria-label="Endpoint" value={exclusionDraft.endpoint_id ?? ""} onChange={(event) => setExclusionDraft(updateExclusion(exclusionDraft, "endpoint_id", event.target.value))}><option value="">—</option>{block.endpoints.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label className="field-label">{L("Fattore", "Factor")}<select aria-label={L("Fattore", "Factor")} value={exclusionDraft.factor_id ?? ""} onChange={(event) => setExclusionDraft({ ...exclusionDraft, factor_id: event.target.value || null })}><option value="">—</option>{block.factors.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label className="field-label">{L("Confronto", "Comparison")}<select aria-label={L("Confronto", "Comparison")} value={exclusionDraft.contrast_id ?? ""} onChange={(event) => setExclusionDraft({ ...exclusionDraft, contrast_id: event.target.value || null })}><option value="">—</option>{block.contrasts.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
            <label className="field-label">{L("Codice dell’unità", "Unit ID")}<input aria-label={L("Codice dell’unità", "Unit ID")} value={exclusionDraft.unit_id ?? ""} onChange={(event) => setExclusionDraft({ ...exclusionDraft, unit_id: event.target.value || null })} /></label>
            {(["group", "author_role", "reason", "impact"] as const).map((field) => <label className="field-label" key={field}>{pick(language, EXCLUSION_FIELD_LABEL[field])}<input aria-label={pick(language, EXCLUSION_FIELD_LABEL[field])} value={exclusionDraft[field] ?? ""} onChange={(event) => setExclusionDraft(updateExclusion(exclusionDraft, field, event.target.value))} /></label>)}
          </div>
          <p className="muted">{L("Fonte", "Source")} <TechToken>{exclusionDraft.evidence_ids.join(", ") || "—"}</TechToken></p>
        </div>
      )}

      <ReasonFields language={language} reason={reason} rationale={rationale} onReason={setReason} onRationale={setRationale} />
      <div className="correction-footnote">{L("Brano di origine collegato", "Linked source passage")}: <TechToken>{evidence?.id ?? "—"}</TechToken></div>
      <div className="form-actions">
        <span className="candidate-note"><Info size={15} aria-hidden="true" /> {isDemo ? L("Demo non scientifica", "Non-scientific demo") : L("Correzione proposta, non un riferimento validato", "Proposed correction, not a validated reference")}</span>
        <button className="button primary compact" disabled={busy || !changed || !draftValid || rationale.trim().length < 8}>
          {busy ? <LoaderCircle className="spin" size={17} /> : <Check size={17} />} {language === "it" ? "Applica e ricalcola" : "Apply and recalculate"}
        </button>
      </div>
    </form>
  );
}
