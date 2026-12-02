/** Schermata "Potenza / Power": calcolo della numerosità in stile G*Power, in parole semplici.
 *
 * Tutti i numeri arrivano dal motore locale (/v1/power/*): qui si raccolgono le
 * dichiarazioni dell'utente e si mostrano risultati, avvisi e blocchi così come
 * li restituisce l'API. Il risultato è candidato (HANDOFF_ONLY), mai un'approvazione.
 */

import { Calculator } from "lucide-react";
import { useId, useState } from "react";

import { TechnicalDetails, TechToken } from "../plainLanguage";
import {
  parseDecimal,
  parseInteger,
  powerCalculate,
  powerCurve,
  toolError,
  type AnalysisMode,
  type EffectDirection,
  type EffectSource,
  type PowerCurve,
  type PowerFamily,
  type SimplePowerRequest,
  type SimplePowerResult,
  type Tail,
  type ToolError,
  type ToolLanguage,
} from "../toolsApi";
import { formatNumber, formatPercent, ToolErrorNotice, tr } from "../tools/ToolCommon";
import { EffectSizeHelper } from "./EffectSizeHelper";
import {
  COHEN_VALUES,
  DESIGN_FIELD_LABEL,
  FAMILIES,
  FAMILY_BY_ID,
  FAMILY_GROUPS,
  MODE_LABEL,
  SCALE_LABEL,
  SOURCE_LABEL,
  type DesignField,
} from "./families";
import { JustificationPanel } from "./JustificationPanel";
import { PowerCurveChart } from "./PowerCurveChart";
import { isLinkable, saveLastPowerCalculation } from "./powerLink";

const MODES: AnalysisMode[] = ["A_PRIORI", "SENSITIVITY", "POST_HOC", "COMPROMISE"];
const SOURCES: EffectSource[] = ["DECLARED_SESOI", "PILOT", "LITERATURE", "COHEN_CONVENTION"];
const DIRECTIONAL_SCALES = new Set(["p_diff", "g", "r"]);

type FieldErrors = Partial<Record<string, string>>;

function fieldLabels(language: ToolLanguage): Record<string, string> {
  const labels: Record<string, string> = {
    effect: tr(language, "Effetto da rilevare", "Effect to detect"),
    effect_rationale: tr(language, "Motivazione dell'effetto", "Rationale for the effect"),
    power: tr(language, "Potenza desiderata", "Desired power"),
    n_total: tr(language, "N analizzabili", "Analysable N"),
    n_per_group: tr(language, "N per gruppo", "N per group"),
    q_ratio: tr(language, "Rapporto tra errori beta e alfa", "Ratio of beta to alpha errors"),
    n_start: tr(language, "N iniziale della curva", "Curve start N"),
    n_stop: tr(language, "N finale della curva", "Curve end N"),
    treatment_assigned_independently: tr(language, "Assegnazione indipendente del trattamento", "Independent assignment of the treatment"),
  };
  for (const [key, value] of Object.entries(DESIGN_FIELD_LABEL)) labels[key] = tr(language, value.it, value.en);
  return labels;
}

export function PowerCalculator({
  language,
  active,
  onOpenInVivo,
}: {
  language: ToolLanguage;
  active: boolean;
  onOpenInVivo?: () => void;
}) {
  const id = useId();
  const decimal = (value: string) => (language === "it" ? value.replace(".", ",") : value);
  const [family, setFamily] = useState<PowerFamily>("T_TWO_SAMPLE");
  const [mode, setMode] = useState<AnalysisMode>("A_PRIORI");
  const [tail, setTail] = useState<Tail>("TWO_SIDED");
  const [alpha, setAlpha] = useState(() => decimal("0.05"));
  const [power, setPower] = useState(() => decimal("0.8"));
  const [allocation, setAllocation] = useState("1");
  const [dropoutPct, setDropoutPct] = useState("0");
  const [comparisons, setComparisons] = useState("1");
  const [unit, setUnit] = useState("");
  const [independent, setIndependent] = useState<"yes" | "no" | "">("");
  const [effect, setEffect] = useState("");
  const [source, setSource] = useState<EffectSource | "">("");
  const [rationale, setRationale] = useState("");
  const [direction, setDirection] = useState<EffectDirection>("INCREASE");
  const [design, setDesign] = useState<Partial<Record<DesignField, string>>>({});
  const [nTotal, setNTotal] = useState("");
  const [qRatio, setQRatio] = useState("1");
  const [helperOpen, setHelperOpen] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SimplePowerResult>();
  const [resultRequest, setResultRequest] = useState<SimplePowerRequest>();
  const [apiError, setApiError] = useState<ToolError>();
  const [curve, setCurve] = useState<PowerCurve>();
  const [curveError, setCurveError] = useState<ToolError>();

  const info = FAMILY_BY_ID[family];
  const perGroup = info.layout === "TWO_GROUP" || info.layout === "K_GROUP";
  const cohen = COHEN_VALUES[info.scale];
  const labels = fieldLabels(language);
  const effectiveTail: Tail = info.directional ? tail : "TWO_SIDED";

  const build = (): { request?: SimplePowerRequest; errors: FieldErrors } => {
    const found: FieldErrors = {};
    const need = tr(language, "Valore non leggibile.", "Value not readable.");
    const alphaValue = parseDecimal(alpha);
    if (alphaValue === undefined || alphaValue <= 0 || alphaValue >= 1)
      found.alpha = tr(language, "Inserisci un numero tra 0 e 1 (es. 0,05).", "Enter a number between 0 and 1 (e.g. 0.05).");
    const powerValue = parseDecimal(power);
    if (powerValue === undefined || powerValue <= 0 || powerValue >= 1)
      found.power = tr(language, "Inserisci un numero tra 0 e 1 (es. 0,8).", "Enter a number between 0 and 1 (e.g. 0.8).");
    const allocationValue = parseDecimal(allocation);
    if (allocationValue === undefined || allocationValue < 0.01 || allocationValue > 100) found.allocation = need;
    const dropoutValue = parseDecimal(dropoutPct);
    if (dropoutValue === undefined || dropoutValue < 0 || dropoutValue >= 100)
      found.dropout = tr(language, "Inserisci una percentuale da 0 a 99.", "Enter a percentage from 0 to 99.");
    const comparisonsValue = parseInteger(comparisons);
    if (comparisonsValue === undefined || comparisonsValue < 1)
      found.comparisons = tr(language, "Inserisci un numero intero, almeno 1.", "Enter a whole number, at least 1.");
    if (!independent)
      found.independent = tr(language, "Rispondi sì o no: la risposta serve al calcolo.", "Answer yes or no: the answer is needed for the calculation.");
    const effectValue = effect.trim() ? parseDecimal(effect) : undefined;
    if (effect.trim() && (effectValue === undefined || effectValue <= 0))
      found.effect = tr(language, "Inserisci un numero maggiore di 0.", "Enter a number greater than 0.");
    if (effect.trim() && !source)
      found.source = tr(language, "Indica da dove viene l'effetto.", "Say where the effect comes from.");
    const rationaleText = rationale.trim();
    if (rationaleText && rationaleText.length < 8)
      found.rationale = tr(language, "Scrivi almeno 8 caratteri.", "Write at least 8 characters.");
    const designValues: Partial<Record<DesignField, number>> = {};
    for (const field of info.design) {
      const raw = (design[field] ?? "").trim();
      if (!raw) continue; // il motore elenca i campi mancanti
      const parsed = DESIGN_FIELD_LABEL[field].integer ? parseInteger(raw) : parseDecimal(raw);
      if (parsed === undefined) found[field] = need;
      else designValues[field] = parsed;
    }
    const nTotalValue = nTotal.trim() ? parseInteger(nTotal) : undefined;
    if (nTotal.trim() && (nTotalValue === undefined || nTotalValue < 1)) found.n_total = need;
    const qValue = qRatio.trim() ? parseDecimal(qRatio) : undefined;
    if (mode === "COMPROMISE" && qRatio.trim() && (qValue === undefined || qValue <= 0)) found.q_ratio = need;
    if (Object.keys(found).length > 0) return { errors: found };

    const request: SimplePowerRequest = {
      family,
      mode,
      tail: effectiveTail,
      alpha: alphaValue,
      power: powerValue,
      allocation_ratio: allocationValue,
      dropout: Math.round((dropoutValue as number) * 100) / 10000,
      multiplicity_m: comparisonsValue,
      experimental_unit: unit.trim() || tr(language, "unità sperimentale", "experimental unit"),
      treatment_assigned_independently: independent === "yes",
      language,
      ...designValues,
    };
    if (effectValue !== undefined) request.effect = effectValue;
    if (source) request.effect_source = source;
    if (rationaleText) request.effect_rationale = rationaleText;
    if (DIRECTIONAL_SCALES.has(info.scale)) request.direction = direction;
    if (mode !== "A_PRIORI" && nTotalValue !== undefined) request.n_total = nTotalValue;
    if (mode === "COMPROMISE" && qValue !== undefined) request.q_ratio = qValue;
    return { request, errors: {} };
  };

  const loadCurve = async (request: SimplePowerRequest, calculated: SimplePowerResult) => {
    setCurve(undefined);
    setCurveError(undefined);
    const effectForCurve = request.effect;
    if (effectForCurve === undefined || effectForCurve === null) return;
    const center =
      perGroup && calculated.required_per_group.length > 0
        ? Math.max(...calculated.required_per_group)
        : calculated.required_total_eu ?? undefined;
    if (!center) return;
    const nStart = Math.max(2, Math.floor(center / 3));
    const nStop = Math.max(nStart + 4, Math.ceil(center * 2));
    try {
      const response = await powerCurve({
        ...request,
        axis: "SAMPLE_SIZE",
        n_start: nStart,
        n_stop: nStop,
        points: Math.min(25, nStop - nStart + 1),
      });
      if (response.power_curve.curve) setCurve(response.power_curve.curve);
    } catch (caught) {
      setCurveError(toolError(caught, language));
    }
  };

  const calculate = async () => {
    const built = build();
    setErrors(built.errors);
    if (!built.request) return;
    const request = built.request;
    setBusy(true);
    setApiError(undefined);
    setResult(undefined);
    setResultRequest(undefined);
    setCurve(undefined);
    setCurveError(undefined);
    try {
      const response = await powerCalculate(request);
      const calculated = response.power_result;
      setResult(calculated);
      setResultRequest(request);
      if (request.mode === "A_PRIORI") {
        saveLastPowerCalculation({
          request,
          result: {
            family: calculated.family,
            required_total_eu: calculated.required_total_eu,
            required_per_group: calculated.required_per_group,
            required_total_with_dropout: calculated.required_total_with_dropout,
            request_digest: calculated.request_digest,
            experimental_unit: calculated.experimental_unit,
          },
          savedAt: new Date().toISOString(),
        });
      }
      await loadCurve(request, calculated);
    } catch (caught) {
      setApiError(toolError(caught, language));
    } finally {
      setBusy(false);
    }
  };

  const fieldError = (key: string) =>
    errors[key] ? (
      <span className="field-error" id={`${id}-${key}-error`}>
        {errors[key]}
      </span>
    ) : null;
  const describedBy = (key: string) => (errors[key] ? `${id}-${key}-error` : undefined);

  const perGroupText = (values: number[]) =>
    values.length === 0 ? undefined : values.every((value) => value === values[0]) ? String(values[0]) : values.join(" / ");

  return (
    <section
      id="power-panel"
      className={`panel tool-screen ${active ? "focused-panel" : ""}`}
      aria-labelledby="power-heading"
    >
      <header className="tool-heading">
        <span className="eyebrow">{tr(language, "Strumenti · Numerosità", "Tools · Sample size")}</span>
        <h2 id="power-heading">
          <Calculator size={22} aria-hidden="true" /> {tr(language, "Potenza e numerosità", "Power and sample size")}
        </h2>
        <p>
          {tr(
            language,
            "Calcola quante unità servono, l'effetto minimo rilevabile o la potenza con un N dato. Funziona anche senza un progetto aperto.",
            "Works out how many units you need, the smallest detectable effect or the power with a given N. Works without an open project.",
          )}
        </p>
        <p className="tool-disclaimer" role="note">
          {tr(
            language,
            "Risultato da confermare con un biostatistico; N-Truth non consiglia test.",
            "Result to be confirmed with a biostatistician; N-Truth does not recommend tests.",
          )}
        </p>
      </header>

      <div className="tool-layout">
        <form
          className="tool-form"
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            void calculate();
          }}
          aria-label={tr(language, "Dati per il calcolo di potenza", "Inputs for the power calculation")}
        >
          <fieldset className="tool-card">
            <legend>{tr(language, "Che cosa confronti", "What you are comparing")}</legend>
            <label className="field-label" htmlFor={`${id}-family`}>
              {tr(language, "Tipo di confronto", "Kind of comparison")}
              <select
                id={`${id}-family`}
                value={family}
                onChange={(event) => {
                  setFamily(event.target.value as PowerFamily);
                  setResult(undefined);
                  setCurve(undefined);
                  setApiError(undefined);
                }}
              >
                {FAMILY_GROUPS.map((group) => (
                  <optgroup key={group.key} label={tr(language, group.it, group.en)}>
                    {FAMILIES.filter((item) => item.group === group.key).map((item) => (
                      <option key={item.id} value={item.id}>
                        {tr(language, item.it, item.en)}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
              <small>
                {tr(language, "Nome tecnico:", "Technical name:")} <TechToken>{family}</TechToken>
              </small>
            </label>

            <fieldset className="tool-radio-group">
              <legend>{tr(language, "Che cosa vuoi sapere", "What you want to know")}</legend>
              {MODES.map((item) => (
                <label key={item}>
                  <input type="radio" name={`${id}-mode`} checked={mode === item} onChange={() => setMode(item)} />
                  {tr(language, MODE_LABEL[item].it, MODE_LABEL[item].en)}
                </label>
              ))}
            </fieldset>

            <label className="field-label" htmlFor={`${id}-unit`}>
              {tr(language, "Unità sperimentale (che cosa conti)", "Experimental unit (what you count)")}
              <input
                id={`${id}-unit`}
                type="text"
                maxLength={200}
                placeholder={tr(language, "es. topo, madre/nidiata, gabbia", "e.g. mouse, dam/litter, cage")}
                value={unit}
                onChange={(event) => setUnit(event.target.value)}
              />
            </label>

            <fieldset
              className={`tool-radio-group tool-required${errors.independent ? " has-error" : ""}`}
              aria-describedby={describedBy("independent")}
            >
              <legend>
                {tr(
                  language,
                  "Il trattamento è assegnato in modo indipendente a ogni unità?",
                  "Is the treatment assigned independently to each unit?",
                )}
              </legend>
              <small className="muted">
                {tr(
                  language,
                  "Rispondi no se, per esempio, tratti la madre e misuri i cuccioli o tratti l'intera gabbia.",
                  "Answer no if, for example, you treat the dam and measure the pups or treat the whole cage.",
                )}
              </small>
              <label>
                <input type="radio" name={`${id}-independent`} checked={independent === "yes"} onChange={() => setIndependent("yes")} />
                {tr(language, "Sì", "Yes")}
              </label>
              <label>
                <input type="radio" name={`${id}-independent`} checked={independent === "no"} onChange={() => setIndependent("no")} />
                {tr(language, "No", "No")}
              </label>
              {fieldError("independent")}
            </fieldset>

            {info.design.length > 0 && (
              <div className="tool-field-grid">
                {info.design.map((field) => (
                  <label key={field} className="field-label" htmlFor={`${id}-${field}`}>
                    {tr(language, DESIGN_FIELD_LABEL[field].it, DESIGN_FIELD_LABEL[field].en)}
                    <input
                      id={`${id}-${field}`}
                      type="text"
                      inputMode={DESIGN_FIELD_LABEL[field].integer ? "numeric" : "decimal"}
                      value={design[field] ?? ""}
                      aria-describedby={describedBy(field)}
                      onChange={(event) => setDesign((current) => ({ ...current, [field]: event.target.value }))}
                    />
                    {fieldError(field)}
                  </label>
                ))}
              </div>
            )}
          </fieldset>

          <fieldset className="tool-card">
            <legend>{tr(language, "Effetto da rilevare", "Effect to detect")}</legend>
            <div className="tool-field-grid">
              <label className="field-label" htmlFor={`${id}-effect`}>
                {tr(language, "Valore dell'effetto", "Effect value")}
                <input
                  id={`${id}-effect`}
                  type="text"
                  inputMode="decimal"
                  value={effect}
                  aria-describedby={describedBy("effect") ?? `${id}-effect-scale`}
                  onChange={(event) => setEffect(event.target.value)}
                />
                <small id={`${id}-effect-scale`}>
                  {tr(language, SCALE_LABEL[info.scale].it, SCALE_LABEL[info.scale].en)}
                  {mode === "SENSITIVITY" && tr(language, " · facoltativo in questa modalità", " · optional in this mode")}
                </small>
                {fieldError("effect")}
              </label>
              <label className="field-label" htmlFor={`${id}-source`}>
                {tr(language, "Da dove viene questo valore", "Where this value comes from")}
                <select
                  id={`${id}-source`}
                  value={source}
                  aria-describedby={describedBy("source")}
                  onChange={(event) => setSource(event.target.value as EffectSource | "")}
                >
                  <option value="">{tr(language, "Scegli…", "Choose…")}</option>
                  {SOURCES.map((item) => (
                    <option key={item} value={item}>
                      {tr(language, SOURCE_LABEL[item].it, SOURCE_LABEL[item].en)}
                    </option>
                  ))}
                </select>
                {fieldError("source")}
              </label>
            </div>
            {DIRECTIONAL_SCALES.has(info.scale) && (
              <label className="field-label" htmlFor={`${id}-direction`}>
                {tr(language, "Verso atteso", "Expected direction")}
                <select id={`${id}-direction`} value={direction} onChange={(event) => setDirection(event.target.value as EffectDirection)}>
                  <option value="INCREASE">{tr(language, "Aumento", "Increase")}</option>
                  <option value="DECREASE">{tr(language, "Diminuzione", "Decrease")}</option>
                </select>
              </label>
            )}
            {source === "COHEN_CONVENTION" && (
              <div className="tool-note" role="note">
                <p>
                  {tr(
                    language,
                    "La convenzione di Cohen è un'ipotesi debole: non dice nulla sulla tua biologia. Se puoi, usa l'effetto minimo che ti interessa, un pilota o la letteratura.",
                    "The Cohen convention is a weak assumption: it says nothing about your biology. If you can, use the smallest effect you care about, a pilot or the literature.",
                  )}
                </p>
                {cohen && (
                  <div className="tool-actions" role="group" aria-label={tr(language, "Valori convenzionali", "Conventional values")}>
                    {cohen.map((value, index) => (
                      <button key={value} type="button" className="button compact" onClick={() => setEffect(decimal(String(value)))}>
                        {[tr(language, "piccolo", "small"), tr(language, "medio", "medium"), tr(language, "grande", "large")][index]}{" "}
                        {formatNumber(language, value)}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}
            <label className="field-label" htmlFor={`${id}-rationale`}>
              {tr(language, "Perché questo valore (motivazione)", "Why this value (rationale)")}
              <textarea
                id={`${id}-rationale`}
                rows={2}
                maxLength={4000}
                value={rationale}
                aria-describedby={describedBy("rationale") ?? `${id}-rationale-hint`}
                onChange={(event) => setRationale(event.target.value)}
              />
              <small id={`${id}-rationale-hint`}>
                {tr(
                  language,
                  "Obbligatoria salvo convenzione di Cohen; almeno 8 caratteri.",
                  "Required except for the Cohen convention; at least 8 characters.",
                )}
              </small>
              {fieldError("rationale")}
            </label>
            <button
              type="button"
              className="link-button"
              aria-expanded={helperOpen}
              aria-controls={`${id}-helper`}
              onClick={() => setHelperOpen((open) => !open)}
            >
              {tr(language, "Aiutami a stimare l'effetto", "Help me estimate the effect")}
            </button>
            <div id={`${id}-helper`} hidden={!helperOpen}>
              {helperOpen && (
                <EffectSizeHelper
                  language={language}
                  scale={info.scale}
                  onUse={(value) => setEffect(decimal(String(Math.round(value * 10000) / 10000)))}
                />
              )}
            </div>
          </fieldset>

          <fieldset className="tool-card">
            <legend>{tr(language, "Soglie e perdite", "Thresholds and losses")}</legend>
            <div className="tool-field-grid">
              <label className="field-label" htmlFor={`${id}-tail`}>
                {tr(language, "Code del test", "Test tails")}
                <select id={`${id}-tail`} value={effectiveTail} onChange={(event) => setTail(event.target.value as Tail)}>
                  <option value="TWO_SIDED">{tr(language, "A due code", "Two-sided")}</option>
                  <option value="ONE_SIDED" disabled={!info.directional}>
                    {tr(language, "A una coda", "One-sided")}
                  </option>
                </select>
                {!info.directional && <small>{tr(language, "Questo test è solo a due code.", "This test is two-sided only.")}</small>}
              </label>
              <label className="field-label" htmlFor={`${id}-alpha`}>
                {tr(language, "Alfa (errore di primo tipo)", "Alpha (type I error)")}
                <input id={`${id}-alpha`} type="text" inputMode="decimal" value={alpha} aria-describedby={describedBy("alpha")} onChange={(event) => setAlpha(event.target.value)} />
                {fieldError("alpha")}
              </label>
              <label className="field-label" htmlFor={`${id}-power`}>
                {tr(language, "Potenza desiderata", "Desired power")}
                <input id={`${id}-power`} type="text" inputMode="decimal" value={power} aria-describedby={describedBy("power")} onChange={(event) => setPower(event.target.value)} />
                {fieldError("power")}
              </label>
              {perGroup && (
                <label className="field-label" htmlFor={`${id}-allocation`}>
                  {tr(language, "Rapporto tra i gruppi (n2/n1)", "Group ratio (n2/n1)")}
                  <input id={`${id}-allocation`} type="text" inputMode="decimal" value={allocation} aria-describedby={describedBy("allocation")} onChange={(event) => setAllocation(event.target.value)} />
                  {fieldError("allocation")}
                </label>
              )}
              <label className="field-label" htmlFor={`${id}-dropout`}>
                {tr(language, "Perdite previste (dropout, %)", "Expected losses (dropout, %)")}
                <input id={`${id}-dropout`} type="text" inputMode="decimal" value={dropoutPct} aria-describedby={describedBy("dropout")} onChange={(event) => setDropoutPct(event.target.value)} />
                {fieldError("dropout")}
              </label>
              <label className="field-label" htmlFor={`${id}-comparisons`}>
                {tr(language, "Numero di confronti", "Number of comparisons")}
                <input id={`${id}-comparisons`} type="text" inputMode="numeric" value={comparisons} aria-describedby={describedBy("comparisons")} onChange={(event) => setComparisons(event.target.value)} />
                {fieldError("comparisons")}
              </label>
              {mode !== "A_PRIORI" && (
                <label className="field-label" htmlFor={`${id}-ntotal`}>
                  {tr(language, "N analizzabili in totale", "Total analysable N")}
                  <input id={`${id}-ntotal`} type="text" inputMode="numeric" value={nTotal} aria-describedby={describedBy("n_total")} onChange={(event) => setNTotal(event.target.value)} />
                  {fieldError("n_total")}
                </label>
              )}
              {mode === "COMPROMISE" && (
                <label className="field-label" htmlFor={`${id}-q`}>
                  {tr(language, "Rapporto tra errori beta e alfa", "Ratio of beta to alpha errors")}
                  <input id={`${id}-q`} type="text" inputMode="decimal" value={qRatio} aria-describedby={describedBy("q_ratio")} onChange={(event) => setQRatio(event.target.value)} />
                  {fieldError("q_ratio")}
                </label>
              )}
            </div>
          </fieldset>

          <div className="tool-actions">
            <button type="submit" className="button primary" disabled={busy}>
              {busy ? tr(language, "Calcolo in corso…", "Calculating…") : tr(language, "Calcola", "Calculate")}
            </button>
            {Object.keys(errors).length > 0 && (
              <span className="field-error" role="alert">
                {tr(language, "Controlla i campi segnalati.", "Check the highlighted fields.")}
              </span>
            )}
          </div>
        </form>

        <div className="tool-results" aria-live="polite">
          {apiError && <ToolErrorNotice error={apiError} language={language} fieldLabels={labels} />}
          {!result && !apiError && (
            <p className="muted tool-empty">
              {tr(language, "Compila i campi e premi Calcola: qui compaiono i numeri.", "Fill in the fields and press Calculate: the numbers appear here.")}
            </p>
          )}
          {result && (
            <PowerResultView
              result={result}
              language={language}
              perGroupText={perGroupText(result.required_per_group)}
            />
          )}
          {result && resultRequest?.mode === "A_PRIORI" && isLinkable({ request: resultRequest, result, savedAt: "" }) && (
            <div className="tool-note" role="note">
              <p>
                {tr(
                  language,
                  "Questo calcolo è disponibile nel Piano in vivo, dove puoi collegarlo al piano.",
                  "This calculation is available in the In-vivo plan, where you can link it to the plan.",
                )}
              </p>
              {onOpenInVivo && (
                <button type="button" className="button compact" onClick={onOpenInVivo}>
                  {tr(language, "Apri il piano in vivo", "Open the in-vivo plan")}
                </button>
              )}
            </div>
          )}
          {curve && (
            <section className="tool-card" aria-labelledby={`${id}-curve-title`}>
              <h3 id={`${id}-curve-title`}>{tr(language, "Curva di potenza", "Power curve")}</h3>
              <PowerCurveChart curve={curve} language={language} perGroup={perGroup} />
            </section>
          )}
          {curveError && <ToolErrorNotice error={curveError} language={language} fieldLabels={labels} />}
          {result && <JustificationPanel language={language} request={resultRequest} />}
        </div>
      </div>
    </section>
  );
}

function PowerResultView({
  result,
  language,
  perGroupText,
}: {
  result: SimplePowerResult;
  language: ToolLanguage;
  perGroupText: string | undefined;
}) {
  const unit = result.experimental_unit;
  return (
    <section className="tool-card power-result" aria-labelledby="power-result-title">
      <h3 id="power-result-title">{tr(language, "Risultato", "Result")}</h3>
      <dl className="tool-big-numbers">
        {result.required_total_eu != null && (
          <div>
            <dt>{tr(language, "N analizzabili", "Analysable N")}</dt>
            <dd>{result.required_total_eu}</dd>
            <dd className="tool-big-unit">{unit}</dd>
          </div>
        )}
        {perGroupText && (
          <div>
            <dt>{tr(language, "Per gruppo", "Per group")}</dt>
            <dd>{perGroupText}</dd>
          </div>
        )}
        {result.required_total_with_dropout != null && (
          <div>
            <dt>{tr(language, "Da arruolare (con dropout)", "To enrol (with dropout)")}</dt>
            <dd>{result.required_total_with_dropout}</dd>
          </div>
        )}
        {result.mode === "SENSITIVITY" && result.effect != null && (
          <div>
            <dt>{tr(language, "Effetto minimo rilevabile", "Smallest detectable effect")}</dt>
            <dd>{formatNumber(language, result.effect)}</dd>
          </div>
        )}
        {result.mode === "COMPROMISE" && result.alpha_effective != null && (
          <div>
            <dt>{tr(language, "Alfa di compromesso", "Compromise alpha")}</dt>
            <dd>{formatNumber(language, result.alpha_effective, 4)}</dd>
          </div>
        )}
      </dl>
      {result.achieved_power != null && (
        <p>
          {tr(language, "Potenza raggiunta:", "Achieved power:")} <strong>{formatPercent(language, result.achieved_power)}</strong>
          {result.target_power != null && (
            <span className="muted">
              {" "}
              ({tr(language, "obiettivo", "target")} {formatPercent(language, result.target_power)})
            </span>
          )}
        </p>
      )}
      {result.summary && <p className="tool-summary">{tr(language, result.summary.it, result.summary.en)}</p>}
      <p className="tool-handoff">
        {tr(
          language,
          "È un candidato da passare al biostatistico: non approva il disegno.",
          "It is a candidate to hand to the biostatistician: it does not approve the design.",
        )}
      </p>

      {result.warnings.length > 0 && (
        <div>
          <h4>{tr(language, "Avvisi", "Warnings")}</h4>
          <ul className="tool-warning-list">
            {result.warnings.map((warning, index) => (
              <li key={index}>{tr(language, warning.it, warning.en)}</li>
            ))}
          </ul>
        </div>
      )}

      {result.sensitivity_table.length > 0 && (
        <div>
          <h4>{tr(language, "Come cambia N se l'effetto cambia", "How N changes if the effect changes")}</h4>
          <div className="d0-table-wrap">
            <table className="tool-table">
              <thead>
                <tr>
                  <th scope="col">{tr(language, "Effetto", "Effect")}</th>
                  <th scope="col">{tr(language, "Potenza", "Power")}</th>
                  <th scope="col">{tr(language, "N analizzabili", "Analysable N")}</th>
                  <th scope="col">{tr(language, "Per gruppo", "Per group")}</th>
                  <th scope="col">{tr(language, "Da arruolare", "To enrol")}</th>
                </tr>
              </thead>
              <tbody>
                {result.sensitivity_table.map((row, index) => (
                  <tr key={index}>
                    <td>{formatNumber(language, row.effect)}</td>
                    <td>{formatPercent(language, row.power)}</td>
                    <td>{row.n_total}</td>
                    <td>{row.n_per_group.length > 0 ? row.n_per_group.join(" / ") : "—"}</td>
                    <td>{row.n_with_dropout}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <TechnicalDetails language={language}>
        <ul className="tool-tech-list">
          <li>
            <TechToken>{result.family}</TechToken> · <TechToken>{result.mode}</TechToken>
            {result.method && <> · <TechToken>{result.method}</TechToken></>}
          </li>
          <li>
            alpha = {formatNumber(language, result.alpha, 4)} · alpha_effective = {formatNumber(language, result.alpha_effective, 5)}
            {result.effect != null && <> · {result.effect_scale ?? "effect"} = {formatNumber(language, result.effect, 4)}</>}
          </li>
          {(result.noncentrality != null || result.critical_value != null || result.degrees_of_freedom.length > 0) && (
            <li>
              {result.noncentrality != null && <>noncentrality = {formatNumber(language, result.noncentrality, 4)} · </>}
              {result.critical_value != null && <>critical = {formatNumber(language, result.critical_value, 4)} · </>}
              {result.degrees_of_freedom.length > 0 && <>df = {result.degrees_of_freedom.map((value) => formatNumber(language, value, 3)).join(", ")}</>}
            </li>
          )}
          {result.assumptions.map((assumption) => (
            <li key={assumption.code}>
              <TechToken>{assumption.code}</TechToken> {assumption.message}
            </li>
          ))}
          <li>
            <TechToken>{result.strategy}</TechToken> · <TechToken>{`scientific_validation_status = ${result.scientific_validation_status}`}</TechToken> ·{" "}
            <TechToken>{result.input_mode}</TechToken>
          </li>
          <li>
            request_digest <TechToken>{result.request_digest}</TechToken>
            {result.plan && <> · plan <TechToken>{result.plan.plan_id}</TechToken></>}
          </li>
        </ul>
      </TechnicalDetails>
    </section>
  );
}
