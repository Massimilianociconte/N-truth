/** Pannello "Aiutami a stimare l'effetto": conversioni con formula e avvisi. */

import { useId, useState } from "react";

import { TechnicalDetails, TechToken } from "../plainLanguage";
import {
  parseDecimal,
  parseInteger,
  powerEffectSize,
  toolError,
  type EffectSizeKind,
  type EffectSizeRequest,
  type EffectSizeResult,
  type ToolError,
  type ToolLanguage,
} from "../toolsApi";
import { formatNumber, ToolErrorNotice, tr } from "../tools/ToolCommon";
import { HELPER_KINDS, type EffectScale } from "./families";

type FieldSpec = {
  key: keyof EffectSizeRequest;
  it: string;
  en: string;
  kind: "decimal" | "integer" | "list" | "integer-list";
  optional?: boolean;
};

const FIELDS: Partial<Record<EffectSizeKind, FieldSpec[]>> = {
  d_from_means: [
    { key: "mean1", it: "Media gruppo 1", en: "Mean group 1", kind: "decimal" },
    { key: "sd1", it: "SD gruppo 1", en: "SD group 1", kind: "decimal" },
    { key: "n1", it: "n gruppo 1", en: "n group 1", kind: "integer" },
    { key: "mean2", it: "Media gruppo 2", en: "Mean group 2", kind: "decimal" },
    { key: "sd2", it: "SD gruppo 2", en: "SD group 2", kind: "decimal" },
    { key: "n2", it: "n gruppo 2", en: "n group 2", kind: "integer" },
  ],
  d_from_t: [
    { key: "t", it: "Valore di t", en: "t value", kind: "decimal" },
    { key: "n1", it: "n gruppo 1", en: "n group 1", kind: "integer" },
    { key: "n2", it: "n gruppo 2", en: "n group 2", kind: "integer" },
  ],
  dz_from_paired_t: [
    { key: "t", it: "Valore di t appaiato", en: "Paired t value", kind: "decimal" },
    { key: "n", it: "Numero di coppie (n)", en: "Number of pairs (n)", kind: "integer" },
  ],
  pilot_conservative_d: [
    { key: "raw_difference", it: "Differenza attesa tra i gruppi (unità della misura)", en: "Expected difference between groups (measurement units)", kind: "decimal" },
    { key: "sd", it: "SD osservata nel pilota", en: "SD observed in the pilot", kind: "decimal" },
    { key: "n", it: "n del pilota", en: "Pilot n", kind: "integer" },
    { key: "confidence", it: "Livello di prudenza per la SD (0,5–0,99; di solito 0,8)", en: "Prudence level for the SD (0.5–0.99; usually 0.8)", kind: "decimal" },
  ],
  f_from_means: [
    { key: "means", it: "Medie dei gruppi, separate da punto e virgola", en: "Group means, separated by semicolons", kind: "list" },
    { key: "sd", it: "SD comune entro i gruppi", en: "Common within-group SD", kind: "decimal" },
    { key: "ns", it: "n per gruppo, separate da punto e virgola (facoltativo)", en: "n per group, separated by semicolons (optional)", kind: "integer-list", optional: true },
  ],
  w_from_proportions: [
    { key: "expected", it: "Proporzioni attese, separate da punto e virgola", en: "Expected proportions, separated by semicolons", kind: "list" },
    { key: "null", it: "Proporzioni sotto l'ipotesi nulla, separate da punto e virgola", en: "Proportions under the null hypothesis, separated by semicolons", kind: "list" },
  ],
  f2_from_r2: [{ key: "r_squared", it: "R² atteso", en: "Expected R²", kind: "decimal" }],
};

const parseList = (value: string, integer: boolean): number[] | undefined => {
  const parts = value.split(/[;\s]+/).filter(Boolean);
  if (parts.length === 0) return undefined;
  const parsed = parts.map((part) => (integer ? parseInteger(part) : parseDecimal(part)));
  return parsed.every((item) => item !== undefined) ? (parsed as number[]) : undefined;
};

export function EffectSizeHelper({
  language,
  scale,
  onUse,
}: {
  language: ToolLanguage;
  scale: EffectScale;
  onUse: (value: number, kind: EffectSizeKind) => void;
}) {
  const baseId = useId();
  const options = HELPER_KINDS.filter((item) => item.scales.includes(scale));
  const [kind, setKind] = useState<EffectSizeKind | "">("");
  const activeKind = options.some((item) => item.kind === kind) ? (kind as EffectSizeKind) : options[0]?.kind;
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<EffectSizeResult>();
  const [error, setError] = useState<ToolError>();
  const [localError, setLocalError] = useState<string>();

  if (!activeKind) {
    return (
      <p className="muted">
        {tr(
          language,
          "Per questo tipo di confronto non ci sono conversioni guidate: indica l'effetto da letteratura, da un pilota o come effetto minimo di interesse.",
          "There are no guided conversions for this kind of comparison: give the effect from literature, a pilot or as the smallest effect of interest.",
        )}
      </p>
    );
  }

  const fields = FIELDS[activeKind] ?? [];

  const compute = async () => {
    setLocalError(undefined);
    setError(undefined);
    setResult(undefined);
    const payload: EffectSizeRequest = { kind: activeKind };
    for (const field of fields) {
      const raw = (values[`${activeKind}.${field.key}`] ?? (field.key === "confidence" ? "0,8" : "")).trim();
      if (!raw) {
        if (field.optional) continue;
        setLocalError(tr(language, `Manca: ${field.it}.`, `Missing: ${field.en}.`));
        return;
      }
      const parsed =
        field.kind === "list"
          ? parseList(raw, false)
          : field.kind === "integer-list"
            ? parseList(raw, true)
            : field.kind === "integer"
              ? parseInteger(raw)
              : parseDecimal(raw);
      if (parsed === undefined) {
        setLocalError(tr(language, `Valore non leggibile: ${field.it}.`, `Value not readable: ${field.en}.`));
        return;
      }
      (payload as Record<string, unknown>)[field.key] = parsed;
    }
    setBusy(true);
    try {
      const response = await powerEffectSize(payload);
      setResult(response.effect_size);
    } catch (caught) {
      setError(toolError(caught, language));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="effect-helper">
      <label className="field-label" htmlFor={`${baseId}-kind`}>
        {tr(language, "Da cosa parti", "What you start from")}
        <select
          id={`${baseId}-kind`}
          value={activeKind}
          onChange={(event) => {
            setKind(event.target.value as EffectSizeKind);
            setResult(undefined);
            setError(undefined);
            setLocalError(undefined);
          }}
        >
          {options.map((item) => (
            <option key={item.kind} value={item.kind}>
              {tr(language, item.it, item.en)}
            </option>
          ))}
        </select>
      </label>
      <div className="tool-field-grid">
        {fields.map((field) => {
          const key = `${activeKind}.${field.key}`;
          return (
            <label key={key} className="field-label" htmlFor={`${baseId}-${field.key}`}>
              {tr(language, field.it, field.en)}
              <input
                id={`${baseId}-${field.key}`}
                type="text"
                inputMode={field.kind === "integer" ? "numeric" : "decimal"}
                value={values[key] ?? (field.key === "confidence" ? "0,8" : "")}
                onChange={(event) => setValues((current) => ({ ...current, [key]: event.target.value }))}
              />
            </label>
          );
        })}
      </div>
      {localError && <p className="field-error" role="alert">{localError}</p>}
      <div className="tool-actions">
        <button type="button" className="button compact" onClick={compute} disabled={busy}>
          {busy ? tr(language, "Calcolo…", "Computing…") : tr(language, "Calcola l'effetto", "Compute the effect")}
        </button>
      </div>
      {error && <ToolErrorNotice error={error} language={language} />}
      {result && (
        <div className="effect-helper-result" aria-live="polite">
          <p>
            <strong>{tr(language, result.formula_name.it, result.formula_name.en)}</strong>
            {": "}
            <span className="tool-inline-number">{formatNumber(language, result.value)}</span>
            {result.planning_value !== result.value && (
              <>
                {" · "}
                {tr(language, "valore per il piano", "value for the plan")}{" "}
                <span className="tool-inline-number">{formatNumber(language, result.planning_value)}</span>
              </>
            )}
          </p>
          <p className="tool-formula">
            {tr(language, "Formula:", "Formula:")} <code>{result.formula}</code>
          </p>
          {result.warnings.length > 0 && (
            <ul className="tool-warning-list">
              {result.warnings.map((warning, index) => (
                <li key={index}>{tr(language, warning.it, warning.en)}</li>
              ))}
            </ul>
          )}
          <button
            type="button"
            className="button compact secondary"
            onClick={() => onUse(result.planning_value, activeKind)}
          >
            {tr(language, "Inserisci questo valore come effetto", "Insert this value as the effect")}
          </button>
          <TechnicalDetails language={language}>
            <p>
              <TechToken>{result.method}</TechToken> · <TechToken>{result.scale}</TechToken>
            </p>
            {Object.keys(result.details).length > 0 && (
              <p>
                {Object.entries(result.details).map(([key, value]) => (
                  <span key={key}>
                    <TechToken>{key}</TechToken> = {formatNumber(language, value, 5)}{" "}
                  </span>
                ))}
              </p>
            )}
          </TechnicalDetails>
        </div>
      )}
    </div>
  );
}
