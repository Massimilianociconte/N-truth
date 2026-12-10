/** Schermata "Piano in vivo / In-vivo plan": aiuto alla pianificazione per animali.
 *
 * Le unità (allocazione, applicazione, misura) sono quelle del modello scelto,
 * dichiarate dall'utente: il motore non le deriva. Sample sheet, lista di
 * randomizzazione e bozza dei Metodi arrivano da /v1/prospective/in-vivo/plan.
 */

import { PawPrint } from "lucide-react";
import { useId, useState } from "react";

import { TechnicalDetails, TechToken } from "../plainLanguage";
import {
  parseInteger,
  planInVivo,
  toolError,
  type InVivoPlanRequest,
  type InVivoPlanResult,
  type InVivoTemplateId,
  type ToolError,
  type ToolLanguage,
} from "../toolsApi";
import { CopyDownloadBar, ToolErrorNotice, tr } from "../tools/ToolCommon";
import { FAMILY_BY_ID } from "../power/families";
import { isLinkable, loadLastPowerCalculation, powerPlanFromCalculation, type StoredPowerCalculation } from "../power/powerLink";
import { csvRows, randomisationCsv } from "./csv";

const TEMPLATES: Array<{ id: InVivoTemplateId; it: string; en: string; hintIt: string; hintEn: string; unitIt: string; unitEn: string }> = [
  {
    id: "animal_individual",
    it: "Ogni animale riceve il trattamento",
    en: "Each animal receives the treatment",
    hintIt: "Si assegna, si tratta e si misura lo stesso animale.",
    hintEn: "The same animal is assigned, treated and measured.",
    unitIt: "Animali per livello",
    unitEn: "Animals per level",
  },
  {
    id: "dam_litter",
    it: "La madre riceve il trattamento, si misurano i cuccioli",
    en: "The dam receives the treatment, the pups are measured",
    hintIt: "Si assegna la madre; i cuccioli della stessa nidiata non sono indipendenti.",
    hintEn: "The dam is assigned; pups from the same litter are not independent.",
    unitIt: "Madri per livello",
    unitEn: "Dams per level",
  },
  {
    id: "cage_level",
    it: "Il trattamento è dato alla gabbia",
    en: "The treatment is given to the cage",
    hintIt: "Si assegna la gabbia (es. dieta, acqua); gli animali della stessa gabbia non sono indipendenti.",
    hintEn: "The cage is assigned (e.g. diet, water); animals in the same cage are not independent.",
    unitIt: "Gabbie per livello",
    unitEn: "Cages per level",
  },
];

const splitList = (value: string) =>
  value
    .split(/[,;\n]/)
    .map((item) => item.trim())
    .filter(Boolean);

type FieldErrors = Partial<Record<string, string>>;

export function InVivoPlanner({
  language,
  active,
  onOpenPower,
}: {
  language: ToolLanguage;
  active: boolean;
  onOpenPower?: () => void;
}) {
  const id = useId();
  const [template, setTemplate] = useState<InVivoTemplateId | "">("");
  const [title, setTitle] = useState("");
  const [species, setSpecies] = useState("");
  const [factor, setFactor] = useState("");
  const [levels, setLevels] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [timepoint, setTimepoint] = useState("");
  const [unitsPerLevel, setUnitsPerLevel] = useState("");
  const [pupsPerLitter, setPupsPerLitter] = useState("");
  const [animalsPerCage, setAnimalsPerCage] = useState("");
  const [cohorts, setCohorts] = useState("");
  const [sexes, setSexes] = useState<Array<"F" | "M">>([]);
  const [blockBy, setBlockBy] = useState<Array<"cohort" | "sex">>([]);
  const [seed, setSeed] = useState("");
  const [blinding, setBlinding] = useState("");
  const [linkPower, setLinkPower] = useState(false);
  const [stored, setStored] = useState<StoredPowerCalculation | undefined>(() => loadLastPowerCalculation());
  const [errors, setErrors] = useState<FieldErrors>({});
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<InVivoPlanResult>();
  const [apiError, setApiError] = useState<ToolError>();

  // Rilegge il calcolo salvato quando la schermata torna visibile.
  const [lastActive, setLastActive] = useState(active);
  if (active !== lastActive) {
    setLastActive(active);
    if (active) setStored(loadLastPowerCalculation());
  }

  const selected = TEMPLATES.find((item) => item.id === template);
  const damLitter = template === "dam_litter";
  const cohortList = splitList(cohorts);
  const effectiveSexes = damLitter ? [] : sexes;
  const effectiveBlockBy = blockBy.filter((item) =>
    item === "cohort" ? cohortList.length > 0 : effectiveSexes.length > 0,
  );
  const linkable = isLinkable(stored);

  const build = (): { request?: InVivoPlanRequest; errors: FieldErrors } => {
    const found: FieldErrors = {};
    const required = tr(language, "Campo obbligatorio.", "Required field.");
    if (!template) found.template = tr(language, "Scegli come è assegnato il trattamento.", "Choose how the treatment is assigned.");
    if (!title.trim()) found.title = required;
    if (!factor.trim()) found.factor = required;
    const levelList = splitList(levels);
    if (levelList.length < 2) found.levels = tr(language, "Servono almeno due livelli, separati da virgola.", "At least two levels are needed, separated by commas.");
    if (!endpoint.trim()) found.endpoint = required;
    if (!timepoint.trim()) found.timepoint = required;
    const units = parseInteger(unitsPerLevel);
    if (units === undefined || units < 1 || units > 1000) found.units = tr(language, "Numero intero da 1 a 1000.", "Whole number from 1 to 1000.");
    const pups = parseInteger(pupsPerLitter);
    if (damLitter && (pups === undefined || pups < 1 || pups > 50)) found.pups = tr(language, "Numero intero da 1 a 50.", "Whole number from 1 to 50.");
    const perCage = parseInteger(animalsPerCage);
    if (template === "cage_level" && (perCage === undefined || perCage < 1 || perCage > 50))
      found.cage = tr(language, "Numero intero da 1 a 50.", "Whole number from 1 to 50.");
    const seedText = seed.trim();
    if (seedText && !/^\d{1,19}$/.test(seedText)) found.seed = tr(language, "Solo cifre (numero intero non negativo).", "Digits only (non-negative whole number).");
    if (Object.keys(found).length > 0 || !template) return { errors: found };

    const request: InVivoPlanRequest = {
      template_id: template,
      title: title.trim(),
      factor_id: factor.trim(),
      factor_levels: levelList,
      endpoint_id: endpoint.trim(),
      timepoint_id: timepoint.trim(),
      allocation_units_per_level: units as number,
      cohort_ids: cohortList,
      sexes: effectiveSexes,
      block_by: effectiveBlockBy,
      language,
    };
    if (species.trim()) request.species_strain = species.trim();
    if (damLitter) request.pups_per_litter = pups;
    if (template === "cage_level") request.animals_per_cage = perCage;
    if (seedText) request.seed = seedText;
    if (blinding.trim()) request.blinding = blinding.trim();
    if (linkPower && linkable && stored) {
      const plan = powerPlanFromCalculation(stored);
      if (plan) request.power_plan = plan;
    }
    return { request, errors: {} };
  };

  const submit = async () => {
    const built = build();
    setErrors(built.errors);
    if (!built.request) return;
    setBusy(true);
    setApiError(undefined);
    setResult(undefined);
    try {
      setResult(await planInVivo(built.request));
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

  const textField = (key: string, label: string, value: string, set: (value: string) => void, options: { hint?: string; numeric?: boolean; placeholder?: string } = {}) => (
    <label className="field-label" htmlFor={`${id}-${key}`}>
      {label}
      <input
        id={`${id}-${key}`}
        type="text"
        inputMode={options.numeric ? "numeric" : undefined}
        value={value}
        placeholder={options.placeholder}
        aria-describedby={describedBy(key)}
        onChange={(event) => set(event.target.value)}
      />
      {options.hint && <small>{options.hint}</small>}
      {fieldError(key)}
    </label>
  );

  const toggle = <T,>(list: T[], value: T) => (list.includes(value) ? list.filter((item) => item !== value) : [...list, value]);

  return (
    <section
      id="invivo-panel"
      className={`panel tool-screen ${active ? "focused-panel" : ""}`}
      aria-labelledby="invivo-heading"
    >
      <header className="tool-heading">
        <span className="eyebrow">{tr(language, "Strumenti · Animali", "Tools · Animals")}</span>
        <h2 id="invivo-heading">
          <PawPrint size={22} aria-hidden="true" /> {tr(language, "Piano in vivo", "In-vivo plan")}
        </h2>
        <p>
          {tr(
            language,
            "Prepara sample sheet, lista di randomizzazione e bozza dei Metodi per esperimenti su animali. Funziona anche senza un progetto aperto.",
            "Prepares a sample sheet, a randomisation list and a Methods draft for animal experiments. Works without an open project.",
          )}
        </p>
        <p className="tool-disclaimer" role="note">
          {tr(
            language,
            "Il calcolo automatico dell'unità sperimentale non copre ancora gli esperimenti in vivo: qui le unità sono quelle che dichiari tu, non derivate. Da rivedere con un biostatistico.",
            "The automatic experimental-unit derivation does not cover in-vivo experiments yet: here the units are the ones you declare, not derived. To review with a biostatistician.",
          )}
        </p>
      </header>

      <div className="tool-layout">
        <form
          className="tool-form"
          noValidate
          aria-label={tr(language, "Dati del piano in vivo", "In-vivo plan inputs")}
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <fieldset className="tool-card tool-template-choice" aria-describedby={describedBy("template")}>
            <legend>{tr(language, "Come è assegnato il trattamento", "How the treatment is assigned")}</legend>
            {TEMPLATES.map((item) => (
              <label key={item.id} className={template === item.id ? "selected" : undefined}>
                <input
                  type="radio"
                  name={`${id}-template`}
                  checked={template === item.id}
                  onChange={() => setTemplate(item.id)}
                />
                <span>
                  <strong>{tr(language, item.it, item.en)}</strong>
                  <small>{tr(language, item.hintIt, item.hintEn)}</small>
                </span>
              </label>
            ))}
            {fieldError("template")}
          </fieldset>

          <fieldset className="tool-card">
            <legend>{tr(language, "Esperimento", "Experiment")}</legend>
            <div className="tool-field-grid">
              {textField("title", tr(language, "Titolo del piano", "Plan title"), title, setTitle)}
              {textField("species", tr(language, "Specie e ceppo (facoltativo)", "Species and strain (optional)"), species, setSpecies, { placeholder: tr(language, "es. topo C57BL/6J", "e.g. mouse C57BL/6J") })}
              {textField("factor", tr(language, "Che cosa cambi (fattore)", "What you change (factor)"), factor, setFactor, { placeholder: tr(language, "es. trattamento", "e.g. treatment") })}
              {textField("levels", tr(language, "Livelli, separati da virgola", "Levels, separated by commas"), levels, setLevels, { placeholder: tr(language, "es. veicolo, farmaco", "e.g. vehicle, drug") })}
              {textField("endpoint", tr(language, "Che cosa misuri", "What you measure"), endpoint, setEndpoint, { placeholder: tr(language, "es. peso corporeo", "e.g. body weight") })}
              {textField("timepoint", tr(language, "Quando misuri", "When you measure"), timepoint, setTimepoint, { placeholder: tr(language, "es. giorno 21", "e.g. day 21") })}
            </div>
          </fieldset>

          <fieldset className="tool-card">
            <legend>{tr(language, "Numeri e gruppi", "Numbers and groups")}</legend>
            <div className="tool-field-grid">
              {textField(
                "units",
                selected ? tr(language, selected.unitIt, selected.unitEn) : tr(language, "Unità per livello", "Units per level"),
                unitsPerLevel,
                setUnitsPerLevel,
                { numeric: true },
              )}
              {damLitter && textField("pups", tr(language, "Cuccioli misurati per nidiata", "Pups measured per litter"), pupsPerLitter, setPupsPerLitter, { numeric: true })}
              {template === "cage_level" && textField("cage", tr(language, "Animali per gabbia", "Animals per cage"), animalsPerCage, setAnimalsPerCage, { numeric: true })}
              {textField("cohorts", tr(language, "Coorti (facoltative, separate da virgola)", "Cohorts (optional, separated by commas)"), cohorts, setCohorts, { placeholder: tr(language, "es. coorte1, coorte2", "e.g. cohort1, cohort2") })}
            </div>
            <fieldset className="tool-inline-choice">
              <legend>{tr(language, "Sessi inclusi", "Sexes included")}</legend>
              {(["F", "M"] as const).map((sex) => (
                <label key={sex}>
                  <input
                    type="checkbox"
                    disabled={damLitter}
                    checked={!damLitter && sexes.includes(sex)}
                    onChange={() => setSexes((current) => toggle(current, sex))}
                  />
                  {sex === "F" ? tr(language, "Femmine", "Females") : tr(language, "Maschi", "Males")}
                </label>
              ))}
              {damLitter && (
                <small className="muted">
                  {tr(language, "Con le madri il sesso non si usa per l'allocazione.", "With dams, sex is not used for allocation.")}
                </small>
              )}
            </fieldset>
            <fieldset className="tool-inline-choice">
              <legend>{tr(language, "Randomizza a blocchi per", "Randomise in blocks by")}</legend>
              <label>
                <input
                  type="checkbox"
                  disabled={cohortList.length === 0}
                  checked={blockBy.includes("cohort") && cohortList.length > 0}
                  onChange={() => setBlockBy((current) => toggle(current, "cohort"))}
                />
                {tr(language, "Coorte", "Cohort")}
              </label>
              <label>
                <input
                  type="checkbox"
                  disabled={effectiveSexes.length === 0}
                  checked={blockBy.includes("sex") && effectiveSexes.length > 0}
                  onChange={() => setBlockBy((current) => toggle(current, "sex"))}
                />
                {tr(language, "Sesso", "Sex")}
              </label>
            </fieldset>
            <div className="tool-field-grid">
              {textField("seed", tr(language, "Seme della randomizzazione (facoltativo)", "Randomisation seed (optional)"), seed, setSeed, {
                numeric: true,
                hint: tr(language, "Se lo lasci vuoto lo genera il motore e lo riporta.", "If left empty the engine generates it and reports it."),
              })}
              {textField("blinding", tr(language, "Cecità dichiarata (facoltativa)", "Declared blinding (optional)"), blinding, setBlinding, {
                placeholder: tr(language, "es. chi misura non conosce il gruppo", "e.g. the person measuring does not know the group"),
              })}
            </div>
          </fieldset>

          <fieldset className="tool-card">
            <legend>{tr(language, "Collegamento al calcolo di potenza", "Link to the power calculation")}</legend>
            {stored && linkable ? (
              <>
                <label className="tool-check">
                  <input type="checkbox" checked={linkPower} onChange={(event) => setLinkPower(event.target.checked)} />
                  <span>
                    {tr(language, "Collega l'ultimo calcolo di potenza", "Link the latest power calculation")}
                    <small>
                      {tr(language, FAMILY_BY_ID[stored.request.family].it, FAMILY_BY_ID[stored.request.family].en)}
                      {" · "}
                      {stored.result.required_per_group.length > 0
                        ? tr(language, `${stored.result.required_per_group.join(" / ")} per gruppo`, `${stored.result.required_per_group.join(" / ")} per group`)
                        : tr(language, `${stored.result.required_total_eu} in totale`, `${stored.result.required_total_eu} in total`)}
                      {" · "}
                      {tr(language, "unità contata:", "counted unit:")} {stored.result.experimental_unit}
                    </small>
                  </span>
                </label>
                <p className="muted">
                  {tr(
                    language,
                    "Il motore confronta l'unità contata nel calcolo con l'unità di allocazione del piano e segnala se non coincidono.",
                    "The engine compares the unit counted in the calculation with the plan's allocation unit and flags it if they differ.",
                  )}
                </p>
              </>
            ) : stored ? (
              <p className="muted">
                {tr(
                  language,
                  "L'ultimo calcolo di potenza usa un tipo di confronto che il piano in vivo non può ancora collegare (servono d, dz, f, f² o w).",
                  "The latest power calculation uses a kind of comparison the in-vivo plan cannot link yet (d, dz, f, f² or w are needed).",
                )}
              </p>
            ) : (
              <p className="muted">
                {tr(
                  language,
                  "Nessun calcolo di potenza in questa sessione. Il collegamento è facoltativo.",
                  "No power calculation in this session. The link is optional.",
                )}{" "}
                {onOpenPower && (
                  <button type="button" className="link-button" onClick={onOpenPower}>
                    {tr(language, "Apri Potenza", "Open Power")}
                  </button>
                )}
              </p>
            )}
          </fieldset>

          <div className="tool-actions">
            <button type="submit" className="button primary" disabled={busy}>
              {busy ? tr(language, "Preparo il piano…", "Preparing the plan…") : tr(language, "Prepara il piano", "Prepare the plan")}
            </button>
            {Object.keys(errors).length > 0 && (
              <span className="field-error" role="alert">
                {tr(language, "Controlla i campi segnalati.", "Check the highlighted fields.")}
              </span>
            )}
          </div>
        </form>

        <div className="tool-results" aria-live="polite">
          {apiError && <ToolErrorNotice error={apiError} language={language} />}
          {!result && !apiError && (
            <p className="muted tool-empty">
              {tr(language, "Scegli il modello, compila i campi e premi Prepara il piano.", "Choose the template, fill in the fields and press Prepare the plan.")}
            </p>
          )}
          {result && <InVivoResultView result={result} language={language} />}
        </div>
      </div>
    </section>
  );
}

/** Le unità arrivano come termini inglesi fissi del modello (``ntruth.prospective.in_vivo._TEMPLATES``). */
const UNIT_TEXT_IT: Record<string, string> = {
  animal: "animale",
  dam: "madre",
  cage: "gabbia",
  pup: "cucciolo",
  "litter, via the dam": "nidiata, tramite la madre",
};

function unitText(value: string, language: ToolLanguage): string {
  return language === "it" ? (UNIT_TEXT_IT[value] ?? value) : value;
}

function InVivoResultView({ result, language }: { result: InVivoPlanResult; language: ToolLanguage }) {
  const units = result.declared_units;
  const rows = csvRows(result.sample_sheet_csv);
  const header = rows[0] ?? result.sample_sheet_columns;
  const body = rows.slice(1);
  const preview = body.slice(0, 12);
  const randomisation = result.randomisation;
  const safeTitle = result.title.replace(/[^\p{L}\p{N}_-]+/gu, "-").slice(0, 60) || "piano";
  const methods = result.methods_draft;
  const link = result.power_link;
  return (
    <>
      <section className="tool-card" aria-labelledby="invivo-units-title">
        <h3 id="invivo-units-title">{tr(language, "Unità del piano", "Plan units")}</h3>
        <p className="tool-declared">{tr(language, "Dichiarate da te, non derivate.", "Declared by you, not derived.")}</p>
        <dl className="tool-dl">
          <div><dt>{tr(language, "Unità assegnata al gruppo", "Unit assigned to the group")}</dt><dd>{unitText(units.allocation_unit, language)}</dd></div>
          <div><dt>{tr(language, "Riceve il trattamento", "Receives the treatment")}</dt><dd>{unitText(units.application_unit, language)}</dd></div>
          {units.exposure_unit && <div><dt>{tr(language, "Esposta al trattamento", "Exposed to the treatment")}</dt><dd>{unitText(units.exposure_unit, language)}</dd></div>}
          <div><dt>{tr(language, "Su cui si misura", "Measured on")}</dt><dd>{unitText(units.measured_on_unit, language)}</dd></div>
          {units.housing_unit && <div><dt>{tr(language, "Stabulazione", "Housing")}</dt><dd>{unitText(units.housing_unit, language)}</dd></div>}
        </dl>
        <p>{language === "it" ? units.nesting_it : units.nesting_en}</p>
        <TechnicalDetails language={language}>
          <p>
            <TechToken>{units.status}</TechToken> · <TechToken>{units.template_id}</TechToken> ·{" "}
            <TechToken>{`allocation_unit = ${units.allocation_unit}`}</TechToken> ·{" "}
            <TechToken>{`scientific_validation_status = ${units.scientific_validation_status}`}</TechToken>
          </p>
        </TechnicalDetails>
      </section>

      {result.warnings.length > 0 && (
        <section className="tool-card" aria-labelledby="invivo-warnings-title">
          <h3 id="invivo-warnings-title">{tr(language, "Avvisi", "Warnings")}</h3>
          <ul className="tool-warning-list">
            {result.warnings.map((warning) => (
              <li key={warning.code}>
                {language === "it" ? warning.message_it : warning.message_en}
              </li>
            ))}
          </ul>
          <TechnicalDetails language={language}>
            <p>{result.warnings.map((warning) => <TechToken key={warning.code}>{warning.code}</TechToken>)}</p>
          </TechnicalDetails>
        </section>
      )}

      {link && (
        <section className="tool-card" aria-labelledby="invivo-link-title">
          <h3 id="invivo-link-title">{tr(language, "Calcolo di potenza collegato", "Linked power calculation")}</h3>
          {link.status === "LINKED" ? (
            <p>
              {tr(language, "Collegato come candidato da rivedere", "Linked as a candidate to review")}
              {link.required_per_group.length > 0 &&
                tr(
                  language,
                  `: chiede ${link.required_per_group.join(" / ")} per gruppo, contati come «${link.counted_unit ?? "—"}».`,
                  `: it asks for ${link.required_per_group.join(" / ")} per group, counted as “${link.counted_unit ?? "—"}”.`,
                )}
            </p>
          ) : (
            <p>
              {tr(language, "Il calcolo collegato si ferma a un controllo: ", "The linked calculation stops at a check: ")}
              {link.blocked_message ?? "—"}
            </p>
          )}
          <TechnicalDetails language={language}>
            <p>
              <TechToken>{link.kind}</TechToken> · <TechToken>{link.status}</TechToken>
              {link.blocked_code && <> · <TechToken>{link.blocked_code}</TechToken></>}
              {link.plan_id && <> · <TechToken>{link.plan_id}</TechToken></>} · <TechToken>{link.strategy}</TechToken>
            </p>
          </TechnicalDetails>
        </section>
      )}

      <section className="tool-card" aria-labelledby="invivo-sheet-title">
        <h3 id="invivo-sheet-title">{tr(language, "Sample sheet", "Sample sheet")}</h3>
        <p className="muted">
          {tr(
            language,
            `Anteprima delle prime ${preview.length} righe su ${body.length}. Il file completo si scarica qui sotto.`,
            `Preview of the first ${preview.length} rows of ${body.length}. Download the full file below.`,
          )}
        </p>
        <div className="d0-table-wrap">
          <table className="tool-table">
            <thead>
              <tr>{header.map((column) => <th key={column} scope="col">{column}</th>)}</tr>
            </thead>
            <tbody>
              {preview.map((row, index) => (
                <tr key={index}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
        <CopyDownloadBar
          language={language}
          groupLabel={tr(language, "Scarica la sample sheet", "Download the sample sheet")}
          baseName={`sample-sheet-${safeTitle}`}
          formats={[{ extension: "csv", text: result.sample_sheet_csv, type: "text/csv" }]}
        />
      </section>

      <section className="tool-card" aria-labelledby="invivo-random-title">
        <h3 id="invivo-random-title">{tr(language, "Lista di randomizzazione", "Randomisation list")}</h3>
        <p>
          {tr(language, "Seme:", "Seed:")} <TechToken>{randomisation.seed}</TechToken>{" "}
          <span className="muted">
            {randomisation.seed_source === "researcher"
              ? tr(language, "(scelto da te)", "(chosen by you)")
              : tr(language, "(generato dal motore: annotalo per poter rifare la stessa lista)", "(generated by the engine: note it down to reproduce the same list)")}
          </span>
        </p>
        <p className="muted">
          {randomisation.blocked_by.length > 0
            ? tr(
                language,
                `Ogni livello riceve lo stesso numero di unità (${unitText(randomisation.allocation_unit, "it")}) dentro ciascun blocco; l'ordine è mescolato dal seme. Le unità annidate seguono la loro unità e non vengono assegnate una per una.`,
                `Each level gets the same number of units (${randomisation.allocation_unit}) within each block; the order is shuffled from the seed. Nested units follow their unit and are never allocated one by one.`,
              )
            : tr(
                language,
                `Ogni livello riceve lo stesso numero di unità (${unitText(randomisation.allocation_unit, "it")}); l'ordine è mescolato dal seme. Le unità annidate seguono la loro unità e non vengono assegnate una per una.`,
                `Each level gets the same number of units (${randomisation.allocation_unit}); the order is shuffled from the seed. Nested units follow their unit and are never allocated one by one.`,
              )}
        </p>
        <div className="d0-table-wrap">
          <table className="tool-table">
            <thead>
              <tr>
                <th scope="col">{tr(language, "Ordine", "Order")}</th>
                <th scope="col">{tr(language, "Unità", "Unit")}</th>
                <th scope="col">{tr(language, "Blocco", "Block")}</th>
                <th scope="col">{tr(language, "Livello assegnato", "Assigned level")}</th>
              </tr>
            </thead>
            <tbody>
              {randomisation.entries.slice(0, 24).map((entry) => (
                <tr key={entry.sequence}>
                  <td>{entry.sequence}</td>
                  <td>{entry.allocation_unit_id}</td>
                  <td>{entry.stratum === "all" ? tr(language, "nessuno", "none") : entry.stratum}</td>
                  <td>{entry.factor_level}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {randomisation.entries.length > 24 && (
          <p className="muted">
            {tr(language, `Mostrate 24 righe su ${randomisation.entries.length}.`, `Showing 24 rows of ${randomisation.entries.length}.`)}
          </p>
        )}
        <CopyDownloadBar
          language={language}
          groupLabel={tr(language, "Scarica la lista di randomizzazione", "Download the randomisation list")}
          baseName={`randomizzazione-${safeTitle}`}
          formats={[{ extension: "csv", text: randomisationCsv(randomisation), type: "text/csv" }]}
        />
        <TechnicalDetails language={language}>
          <p>
            <TechToken>{randomisation.list_id}</TechToken> · <TechToken>{randomisation.algorithm}</TechToken> ·{" "}
            <TechToken>{randomisation.rng}</TechToken> · Python {randomisation.python_version}
            {randomisation.blocked_by.length > 0 && <> · blocked_by {randomisation.blocked_by.join(", ")}</>}
          </p>
          <p>{randomisation.algorithm_description}</p>
        </TechnicalDetails>
      </section>

      <section className="tool-card" aria-labelledby="invivo-methods-title">
        <h3 id="invivo-methods-title">{tr(language, "Bozza dei Metodi", "Methods draft")}</h3>
        <pre className="tool-pre">{methods}</pre>
        <CopyDownloadBar
          language={language}
          groupLabel={tr(language, "Copia o scarica la bozza dei Metodi", "Copy or download the Methods draft")}
          copyLabel={tr(language, "Copia la bozza", "Copy the draft")}
          copyValue={methods}
          baseName={`metodi-${safeTitle}`}
          formats={[
            { extension: "md", text: methods, type: "text/markdown" },
            { extension: "txt", text: methods },
          ]}
        />
        {result.methods_withheld.length > 0 && (
          <TechnicalDetails
            language={language}
            summary={tr(language, "Frasi non incluse nella bozza", "Sentences left out of the draft")}
          >
            <ul>
              {result.methods_withheld.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </TechnicalDetails>
        )}
      </section>

      <p className="tool-disclaimer" role="note">
        {language === "it" ? result.derivation_lane_statement_it : result.derivation_lane_statement_en}
      </p>
      <TechnicalDetails language={language}>
        <p>
          <TechToken>{result.contract}</TechToken> {result.contract_version} · <TechToken>{result.plan_id}</TechToken> ·{" "}
          <TechToken>{result.derivation_lane_status}</TechToken> · <TechToken>{result.strategy}</TechToken> ·{" "}
          <TechToken>{`scientific_validation_status = ${result.scientific_validation_status}`}</TechToken>
        </p>
      </TechnicalDetails>
    </>
  );
}
