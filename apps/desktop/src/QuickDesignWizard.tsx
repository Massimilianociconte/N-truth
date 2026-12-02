import { Check, ChevronLeft, ChevronRight, Download, LoaderCircle } from "lucide-react";
import { useMemo, useState } from "react";

import {
  ApiError,
  apiErrorCode,
  apiErrorIssueId,
  buildQuickDesignSubmission,
} from "./api";
import type {
  GuidedAnswerStatus,
  GuidedIdSetAnswer,
  GuidedQuickDesignBuildResponse,
  GuidedQuickDesignDraft,
  GuidedTextAnswer,
  ProspectiveArtifactV8,
  QuickDesignV8Response,
} from "./types";
import { artifactLabel, pick, PlainTyped, TechnicalDetails, TechToken, TYPED_STATE_LABEL } from "./plainLanguage";

type EditableAnswer = {
  status: GuidedAnswerStatus;
  value: string;
  rationale: string;
};

const emptyAnswer = (): EditableAnswer => ({
  status: "PROVIDED",
  value: "",
  rationale: "",
});

function reviewedText(answer: EditableAnswer): GuidedTextAnswer {
  return answer.status === "PROVIDED"
    ? { status: "PROVIDED", value: answer.value.trim() }
    : { status: "NOT_AVAILABLE", rationale: answer.rationale.trim() };
}

function reviewedIds(answer: EditableAnswer): GuidedIdSetAnswer {
  return answer.status === "PROVIDED"
    ? {
        status: "PROVIDED",
        values: answer.value
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean),
      }
    : { status: "NOT_AVAILABLE", rationale: answer.rationale.trim() };
}

function completeAnswer(answer: EditableAnswer): boolean {
  return answer.status === "PROVIDED"
    ? Boolean(answer.value.trim())
    : Boolean(answer.rationale.trim());
}

function AnswerField({
  label,
  hint,
  answer,
  onChange,
  language,
  disabled = false,
}: {
  label: string;
  hint?: string;
  answer: EditableAnswer;
  onChange: (answer: EditableAnswer) => void;
  language: "it" | "en";
  disabled?: boolean;
}) {
  const it = language === "it";
  const reasonLabel = it ? `${label}: perché non è disponibile` : `${label}: why it is not available`;
  const statusLabel = it ? `${label}: è disponibile?` : `${label}: is it available?`;
  return (
    <div className="guided-answer">
      <label className="field-label">
        {statusLabel}
        <select
          aria-label={statusLabel}
          disabled={disabled}
          value={answer.status}
          onChange={(event) =>
            onChange({
              status: event.target.value as GuidedAnswerStatus,
              value: "",
              rationale: "",
            })
          }
        >
          <option value="PROVIDED">{it ? "Sì, lo inserisco" : "Yes, I will enter it"}</option>
          <option value="NOT_AVAILABLE">{it ? "Non disponibile: spiego perché" : "Not available: I explain why"}</option>
        </select>
      </label>
      <label className="field-label">
        {answer.status === "PROVIDED" ? label : reasonLabel}
        <input
          aria-label={answer.status === "PROVIDED" ? label : reasonLabel}
          disabled={disabled}
          value={answer.status === "PROVIDED" ? answer.value : answer.rationale}
          onChange={(event) =>
            onChange({
              ...answer,
              [answer.status === "PROVIDED" ? "value" : "rationale"]:
                event.target.value,
            })
          }
        />
        {hint && answer.status === "PROVIDED" && <small>{hint}</small>}
      </label>
    </div>
  );
}

export function downloadProspectiveArtifact(artifact: ProspectiveArtifactV8): void {
  const blob = new Blob([artifact.content], { type: artifact.media_type });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${artifact.kind.toLowerCase()}-${artifact.content_checksum.slice(0, 12)}`;
  anchor.click();
  URL.revokeObjectURL(url);
}

type WizardError = { message: string; technical?: string; inVivo?: boolean };

const IN_VIVO_UNITS_ERROR = "guided_template_in_vivo_units";

type GuidedInVivoDetail = {
  type?: string;
  msg?: string;
  ctx?: { fields?: string[]; terms?: string[]; message_it?: string; message_en?: string };
};

/** 422 del motore: le unità indicate sono animali, il percorso guidato è solo per colture. */
function inVivoUnitsError(error: unknown, language: "it" | "en"): WizardError | undefined {
  if (!(error instanceof ApiError) || error.status !== 422 || !Array.isArray(error.detail)) return undefined;
  const item = (error.detail as GuidedInVivoDetail[]).find((entry) => entry?.type === IN_VIVO_UNITS_ERROR);
  if (!item) return undefined;
  const terms = (item.ctx?.terms ?? []).join(", ");
  const it = language === "it";
  return {
    inVivo: true,
    message: it
      ? `Questo percorso guidato è per colture cellulari. Le unità che hai indicato${terms ? ` (${terms})` : ""} sono animali o gruppi di animali: per un esperimento su animali usa il Piano in vivo. La sorgente biologica può comunque essere un animale, per esempio fibroblasti embrionali di topo.`
      : `This guided path is for cell cultures. The units you entered${terms ? ` (${terms})` : ""} are animals or groups of animals: for an animal experiment use the In-vivo plan. The biological source can still be an animal, for example mouse embryonic fibroblasts.`,
    technical: [
      IN_VIVO_UNITS_ERROR,
      (item.ctx?.fields ?? []).join(", "),
      it ? item.ctx?.message_it : item.ctx?.message_en,
    ]
      .filter(Boolean)
      .join(" · "),
  };
}

function scientificError(error: unknown, language: "it" | "en"): WizardError {
  const it = language === "it";
  const inVivo = inVivoUnitsError(error, language);
  if (inVivo) return inVivo;
  if (
    error instanceof ApiError &&
    error.status === 409 &&
    apiErrorCode(error) === "SCIENTIFIC_REVIEW_REQUIRED"
  ) {
    const issue = apiErrorIssueId(error);
    return {
      message: it
        ? "Revisione scientifica richiesta: questo caso va rivisto da un esperto prima di calcolare il risultato."
        : "Scientific review required: an expert must review this case before the result can be computed.",
      technical: `${issue ? `${issue} · ` : ""}${error.message}`,
    };
  }
  return {
    message: it
      ? "Il calcolo non è stato completato. Controlla i campi e riprova; se il problema resta, apri i dettagli tecnici."
      : "The computation did not complete. Check the fields and try again; if it persists, open the technical details.",
    technical: error instanceof Error ? error.message : undefined,
  };
}

export function QuickDesignWizard({
  language,
  onComplete,
  initialStep = 1,
  onOpenInVivo,
}: {
  language: "it" | "en";
  onComplete: (response: QuickDesignV8Response) => void;
  initialStep?: number;
  /** Porta alla schermata Piano in vivo (chiude il dialogo di import). */
  onOpenInVivo?: () => void;
}) {
  const [step, setStep] = useState(initialStep);
  const [blockTitle, setBlockTitle] = useState("");
  const [source, setSource] = useState(emptyAnswer);
  const [preparation, setPreparation] = useState(emptyAnswer);
  const [biologicalSourceUnit, setBiologicalSourceUnit] = useState(emptyAnswer);
  const [candidateUnit, setCandidateUnit] = useState(emptyAnswer);
  const [factor, setFactor] = useState("");
  const [factorLevels, setFactorLevels] = useState("");
  const [contrast, setContrast] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [timepoint, setTimepoint] = useState("");
  const [estimand, setEstimand] = useState("");
  const [population, setPopulation] = useState("");
  const [inferenceLevel, setInferenceLevel] = useState("");
  const [assignmentUnit, setAssignmentUnit] = useState(emptyAnswer);
  const [assignmentIds, setAssignmentIds] = useState(emptyAnswer);
  const [applicationUnit, setApplicationUnit] = useState(emptyAnswer);
  const [applicationIds, setApplicationIds] = useState(emptyAnswer);
  const [intervention, setIntervention] = useState(emptyAnswer);
  const [exposureUnit, setExposureUnit] = useState(emptyAnswer);
  const [exposedIds, setExposedIds] = useState(emptyAnswer);
  const [exposurePathway, setExposurePathway] = useState(emptyAnswer);
  const [exposureContainer, setExposureContainer] = useState(emptyAnswer);
  const [interference, setInterference] = useState<"UNKNOWN" | "POSSIBLE">("UNKNOWN");
  const [interferenceRationale, setInterferenceRationale] = useState("");
  const [timing, setTiming] = useState<
    "BEFORE" | "AFTER" | "SAME_EVENT" | "OVERLAPS" | "UNKNOWN"
  >("UNKNOWN");
  const [timingRationale, setTimingRationale] = useState("");
  const [plannedUnit, setPlannedUnit] = useState(emptyAnswer);
  const [groups, setGroups] = useState([
    { groupId: "", cohort: emptyAnswer(), factorLevel: "", count: 1 },
    { groupId: "", cohort: emptyAnswer(), factorLevel: "", count: 1 },
  ]);
  const [preview, setPreview] = useState<GuidedQuickDesignBuildResponse>();
  const [reviewFocusPredicate, setReviewFocusPredicate] = useState("");
  const [actorRole, setActorRole] = useState("");
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<WizardError>();

  const factorLevelValues = useMemo(
    () =>
      factorLevels
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    [factorLevels],
  );

  const stepComplete = {
    1: Boolean(blockTitle.trim()),
    2: [source, preparation, biologicalSourceUnit, candidateUnit].every(completeAnswer),
    3:
      [factor, contrast, endpoint, timepoint, estimand, population, inferenceLevel].every(
        (item) => Boolean(item.trim()),
      ) && factorLevelValues.length >= 2,
    4:
      [
        assignmentUnit,
        assignmentIds,
        applicationUnit,
        applicationIds,
        intervention,
        exposureUnit,
        exposedIds,
        exposurePathway,
        exposureContainer,
      ].every(completeAnswer) &&
      Boolean(interferenceRationale.trim()) &&
      (timing !== "UNKNOWN" || Boolean(timingRationale.trim())),
    5:
      completeAnswer(plannedUnit) &&
      groups.every(
        (group) =>
          Boolean(group.groupId.trim()) &&
          completeAnswer(group.cohort) &&
          Boolean(group.factorLevel.trim()) &&
          group.count >= 1,
      ),
  }[step];

  const draft = (): GuidedQuickDesignDraft => ({
    template_id: "simple_cell_culture",
    block_title: blockTitle.trim(),
    source_description: reviewedText(source),
    preparation_description: reviewedText(preparation),
    biological_source_unit_type: reviewedText(biologicalSourceUnit),
    candidate_unit_type: reviewedText(candidateUnit),
    factor_id: factor.trim(),
    factor_levels: factorLevelValues,
    contrast_id: contrast.trim(),
    endpoint_id: endpoint.trim(),
    timepoint_id: timepoint.trim(),
    estimand: estimand.trim(),
    population_scope: population.trim(),
    inference_level: inferenceLevel.trim(),
    assignment_unit_type: reviewedText(assignmentUnit),
    assignment_unit_ids: reviewedIds(assignmentIds),
    application_unit_type: reviewedText(applicationUnit),
    application_unit_ids: reviewedIds(applicationIds),
    intervention_id: reviewedText(intervention),
    effective_exposure_unit_type: reviewedText(exposureUnit),
    exposed_unit_ids: reviewedIds(exposedIds),
    exposure_pathway: reviewedText(exposurePathway),
    exposure_container: reviewedText(exposureContainer),
    interference: {
      status: interference,
      rationale: interferenceRationale.trim(),
    },
    assignment_to_application_timing:
      timing === "UNKNOWN"
        ? { status: "NOT_AVAILABLE", rationale: timingRationale.trim() }
        : { status: "PROVIDED", relation: timing },
    planned_unit_type: reviewedText(plannedUnit),
    planned_groups: groups.map((group) => ({
      group_id: group.groupId.trim(),
      cohort_id: reviewedText(group.cohort),
      factor_level: group.factorLevel.trim(),
      planned_count: group.count,
    })),
  });

  const generatePreview = async () => {
    setBusy(true);
    setError(undefined);
    try {
      const response = await buildQuickDesignSubmission({
        action: "PREVIEW",
        draft: draft(),
      });
      setPreview(response);
      setReviewFocusPredicate("");
      setReviewed(false);
    } catch (caught) {
      setError(scientificError(caught, language));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!preview || !reviewFocusPredicate || !reviewed) return;
    setBusy(true);
    setError(undefined);
    try {
      const confirmed = await buildQuickDesignSubmission({
        action: "CONFIRM",
        draft: draft(),
        confirmation: {
          preview_checksum: preview.preview_checksum,
          review_focus_predicate_id: reviewFocusPredicate,
          actor_role: actorRole.trim(),
          confirmed_at: new Date().toISOString(),
        },
      });
      const result = confirmed.canonical_result.value;
      if (!result) {
        throw new Error("BUILT response did not contain the atomic canonical result.");
      }
      onComplete(result);
    } catch (caught) {
      setError(scientificError(caught, language));
    } finally {
      setBusy(false);
    }
  };

  const it = language === "it";
  const t = (italian: string, english: string) => (it ? italian : english);

  const textField = (
    label: string,
    value: string,
    setValue: (value: string) => void,
    disabled = false,
    hint?: string,
  ) => (
    <label className="field-label">
      {label}
      <input
        aria-label={label}
        disabled={disabled}
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
      {hint && <small>{hint}</small>}
    </label>
  );

  const stepNames = it
    ? ["Esperimento", "Materiale biologico", "Domanda", "Trattamento", "Piano e controllo"]
    : ["Experiment", "Biological material", "Question", "Treatment", "Plan and check"];

  return (
    <section className="guided-wizard" aria-label={t("Descrizione guidata dell’esperimento", "Guided experiment description")}>
      <div className="guided-progress" aria-label={t("Avanzamento", "Progress")}>
        <strong>{t(`Passo ${step} di 5`, `Step ${step} of 5`)}</strong>
        <span>{stepNames[step - 1]}</span>
        <progress max={5} value={step} />
      </div>

      {step === 1 && (
        <div className="guided-step">
          <label className="field-label">
            {t("Tipo di esperimento", "Experiment type")}
            <select aria-label={t("Tipo di esperimento", "Experiment type")} value="simple_cell_culture" disabled>
              <option value="simple_cell_culture">{t("Coltura cellulare semplice", "Simple cell culture")}</option>
            </select>
            <small>{t("Per ora è disponibile solo questo modello.", "Only this template is available for now.")}</small>
          </label>
          {textField(t("Titolo dell’esperimento", "Experiment title"), blockTitle, setBlockTitle)}
        </div>
      )}

      {step === 2 && (
        <div className="guided-step guided-grid">
          <AnswerField language={language} label={t("Origine del materiale biologico", "Origin of the biological material")} hint={t("es. colture primarie di fibroblasti", "e.g. primary fibroblast cultures")} answer={source} onChange={setSource} />
          <AnswerField language={language} label={t("Come è stato preparato", "How it was prepared")} hint={t("es. una preparazione di coltura per donatore", "e.g. one culture preparation per donor")} answer={preparation} onChange={setPreparation} />
          <AnswerField
            language={language}
            label={t("Unità di origine", "Source unit")}
            hint={t("es. donatore, animale, preparazione di coltura", "e.g. donor, animal, culture preparation")}
            answer={biologicalSourceUnit}
            onChange={setBiologicalSourceUnit}
          />
          <AnswerField language={language} label={t("Unità sperimentale candidata", "Candidate experimental unit")} hint={t("es. pozzetto, piastra", "e.g. well, plate")} answer={candidateUnit} onChange={setCandidateUnit} />
        </div>
      )}

      {step === 3 && (
        <div className="guided-step guided-grid">
          {textField(t("Fattore", "Factor"), factor, setFactor, false, t("Cosa cambi tra i gruppi, es. trattamento", "What differs between groups, e.g. treatment"))}
          {textField(t("Livelli del fattore", "Factor levels"), factorLevels, setFactorLevels, false, t("Almeno due, separati da virgola, es. veicolo, farmaco", "At least two, comma-separated, e.g. vehicle, drug"))}
          {textField(t("Confronto principale", "Main comparison"), contrast, setContrast, false, t("es. veicolo_vs_farmaco", "e.g. vehicle_vs_drug"))}
          {textField("Endpoint", endpoint, setEndpoint, false, t("Cosa misuri, es. vitalità", "What you measure, e.g. viability"))}
          {textField("Timepoint", timepoint, setTimepoint, false, t("Quando misuri, es. T24H", "When you measure, e.g. T24H"))}
          {textField(t("Effetto da stimare (estimand)", "Effect to estimate (estimand)"), estimand, setEstimand, false, t("es. differenza tra medie", "e.g. mean difference"))}
          {textField(t("A chi si applica il risultato", "Who the result applies to"), population, setPopulation, false, t("Popolazione o insieme di unità a cui estendi la conclusione", "Population or set of units your conclusion extends to"))}
          {textField(t("Livello a cui trai la conclusione", "Level you draw conclusions at"), inferenceLevel, setInferenceLevel, false, t("es. coltura, animale", "e.g. culture, animal"))}
        </div>
      )}

      {step === 4 && (
        <div className="guided-step guided-grid">
          <AnswerField
            language={language}
            label={t("Unità a cui assegni il trattamento", "Unit you assign the treatment to")}
            hint={t("es. pozzetto, piastra, animale", "e.g. well, plate, animal")}
            answer={assignmentUnit}
            onChange={setAssignmentUnit}
          />
          <AnswerField
            language={language}
            label={t("Codici delle unità assegnate", "IDs of the assigned units")}
            hint={t("Separati da virgola", "Comma-separated")}
            answer={assignmentIds}
            onChange={setAssignmentIds}
          />
          <AnswerField
            language={language}
            label={t("Unità su cui applichi il trattamento", "Unit you apply the treatment to")}
            answer={applicationUnit}
            onChange={setApplicationUnit}
          />
          <AnswerField
            language={language}
            label={t("Codici delle unità trattate", "IDs of the treated units")}
            hint={t("Separati da virgola", "Comma-separated")}
            answer={applicationIds}
            onChange={setApplicationIds}
          />
          <AnswerField language={language} label={t("Intervento", "Intervention")} hint={t("es. lotto del farmaco", "e.g. drug batch")} answer={intervention} onChange={setIntervention} />
          <AnswerField
            language={language}
            label={t("Unità realmente esposta al trattamento", "Unit actually exposed to the treatment")}
            answer={exposureUnit}
            onChange={setExposureUnit}
          />
          <AnswerField language={language} label={t("Codici delle unità esposte", "IDs of the exposed units")} hint={t("Separati da virgola", "Comma-separated")} answer={exposedIds} onChange={setExposedIds} />
          <AnswerField
            language={language}
            label={t("Come arriva il trattamento", "How the treatment reaches the unit")}
            hint={t("es. aggiunta diretta al terreno", "e.g. added directly to the medium")}
            answer={exposurePathway}
            onChange={setExposurePathway}
          />
          <AnswerField
            language={language}
            label={t("Contenitore durante l’esposizione", "Container during exposure")}
            hint={t("es. piastra-01", "e.g. plate-01")}
            answer={exposureContainer}
            onChange={setExposureContainer}
          />
          <label className="field-label">
            {t("Le unità possono influenzarsi a vicenda?", "Can units affect each other?")}
            <select
              aria-label={t("Le unità possono influenzarsi a vicenda?", "Can units affect each other?")}
              value={interference}
              onChange={(event) => setInterference(event.target.value as "UNKNOWN" | "POSSIBLE")}
            >
              <option value="UNKNOWN">{t("Non so", "I don't know")}</option>
              <option value="POSSIBLE">{t("Sì, è possibile", "Yes, possibly")}</option>
            </select>
          </label>
          {textField(t("Spiega la risposta sull’influenza tra unità", "Explain your answer on units affecting each other"), interferenceRationale, setInterferenceRationale, false, t("es. i pozzetti condividono la stessa piastra", "e.g. wells share the same plate"))}
          <label className="field-label">
            {t("Quando assegni il trattamento rispetto a quando lo applichi?", "When do you assign the treatment relative to applying it?")}
            <select
              aria-label={t("Quando assegni il trattamento rispetto a quando lo applichi?", "When do you assign the treatment relative to applying it?")}
              value={timing}
              onChange={(event) =>
                setTiming(event.target.value as typeof timing)
              }
            >
              <option value="UNKNOWN">{t("Non so", "I don't know")}</option>
              <option value="BEFORE">{t("Prima", "Before")}</option>
              <option value="AFTER">{t("Dopo", "After")}</option>
              <option value="SAME_EVENT">{t("Nello stesso momento", "At the same moment")}</option>
              <option value="OVERLAPS">{t("I due momenti si sovrappongono", "The two overlap")}</option>
            </select>
          </label>
          {timing === "UNKNOWN" &&
            textField(t("Perché il momento non è noto", "Why the timing is unknown"), timingRationale, setTimingRationale)}
        </div>
      )}

      {step === 5 && (
        <div className="guided-step">
          <AnswerField
            language={language}
            label={t("Unità che conti nel piano", "Unit you count in the plan")}
            hint={t("es. pozzetto", "e.g. well")}
            answer={plannedUnit}
            onChange={setPlannedUnit}
            disabled={Boolean(preview)}
          />
          <div className="guided-groups" aria-label={t("Gruppi e conteggi pianificati", "Planned groups and counts")}>
            {groups.map((group, index) => (
              <div className="guided-group-row" key={`planned-group-${index + 1}`}>
                {textField(
                  t(`Gruppo ${index + 1}`, `Group ${index + 1}`),
                  group.groupId,
                  (value) =>
                    setGroups((current) =>
                      current.map((item, itemIndex) =>
                        itemIndex === index ? { ...item, groupId: value } : item,
                      ),
                    ),
                  Boolean(preview),
                )}
                <AnswerField
                  language={language}
                  label={t(`Coorte del gruppo ${index + 1}`, `Group ${index + 1} cohort`)}
                  answer={group.cohort}
                  disabled={Boolean(preview)}
                  onChange={(cohort) =>
                    setGroups((current) =>
                      current.map((item, itemIndex) =>
                        itemIndex === index ? { ...item, cohort } : item,
                      ),
                    )
                  }
                />
                {textField(
                  t(`Livello del fattore nel gruppo ${index + 1}`, `Group ${index + 1} factor level`),
                  group.factorLevel,
                  (value) =>
                    setGroups((current) =>
                      current.map((item, itemIndex) =>
                        itemIndex === index ? { ...item, factorLevel: value } : item,
                      ),
                    ),
                  Boolean(preview),
                )}
                <label className="field-label">
                  {t(`Unità nel gruppo ${index + 1}`, `Units in group ${index + 1}`)}
                  <input
                    aria-label={t(`Unità nel gruppo ${index + 1}`, `Units in group ${index + 1}`)}
                    type="number"
                    min={1}
                    disabled={Boolean(preview)}
                    value={group.count}
                    onChange={(event) =>
                      setGroups((current) =>
                        current.map((item, itemIndex) =>
                          itemIndex === index
                            ? { ...item, count: Number(event.target.value) }
                            : item,
                        ),
                      )
                    }
                  />
                </label>
              </div>
            ))}
          </div>

          {!preview ? (
            <button
              type="button"
              className="button primary"
              disabled={!stepComplete || busy}
              onClick={generatePreview}
            >
              {busy ? <LoaderCircle className="spin" size={18} /> : <Check size={18} />}
              {t("Mostra l’anteprima da controllare", "Show the preview to check")}
            </button>
          ) : (
            <section className="guided-review" aria-label={t("Anteprima da controllare", "Preview to check")}>
              <p className="preview-authority" data-testid="preview-authority">
                {t(
                  "Anteprima da controllare: non è il risultato finale e non approva il disegno. I campi qui sopra sono bloccati; torna indietro per modificarli.",
                  "Preview to check: it is not the final result and does not approve the design. The fields above are locked; go back to change them.",
                )}
              </p>
              <ul className="guided-status-list">
                <li><PlainTyped language={language} token={preview.summary.scenario_coverage_status} /></li>
                <li><PlainTyped language={language} token={preview.summary.strategy_module_status} /></li>
                <li><PlainTyped language={language} token={preview.state} /></li>
              </ul>
              <dl className="v8-definition-grid">
                <div><dt>{t("Unità pianificate in totale", "Total planned units")}</dt><dd>{preview.summary.planned_unit_total}</dd></div>
                <div>
                  <dt>{t("Informazioni fornite", "Information provided")}</dt>
                  <dd><code>{preview.summary.provided_field_ids.join(" · ") || "—"}</code></dd>
                </div>
                <div>
                  <dt>{t("Informazioni ancora non note", "Information still unknown")}</dt>
                  <dd><code>{preview.summary.unknown_field_ids.join(" · ") || "—"}</code></dd>
                </div>
                <div>
                  <dt>{t("Limiti noti di questo modello", "Known limits of this template")}</dt>
                  <dd><code>{preview.summary.known_profile_gaps.join(" · ")}</code></dd>
                </div>
              </dl>
              <TechnicalDetails language={language}>
                <dl className="v8-definition-grid">
                  <div><dt>experiment_block_id</dt><dd><code>{preview.summary.experiment_block_id}</code></dd></div>
                  <div><dt>inferential_query_id</dt><dd><code>{preview.summary.inferential_query_id}</code></dd></div>
                  <div><dt>preview_checksum</dt><dd><code>{preview.preview_checksum}</code></dd></div>
                </dl>
              </TechnicalDetails>
              <fieldset className="guided-questions">
                <legend>{t("Quale punto vuoi controllare per primo?", "Which point do you want to check first?")}</legend>
                {preview.visible_questions.map((question) => (
                  <label key={question.question_id}>
                    <input
                      type="radio"
                      name="review-focus-theory-question"
                      aria-label={question.text}
                      checked={reviewFocusPredicate === question.predicate_id}
                      onChange={() => setReviewFocusPredicate(question.predicate_id)}
                    />
                    <span>
                      <strong>{question.text}</strong>
                      <small>
                        {TYPED_STATE_LABEL[question.priority_state]
                          ? pick(language, TYPED_STATE_LABEL[question.priority_state])
                          : t("Priorità", "Priority")}{" "}
                        <TechToken>{question.priority_state}</TechToken>
                      </small>
                      <small>{question.priority_review.rationale}</small>
                      {question.known_gap_rationales.map((rationale) => (
                        <small key={rationale}>{rationale}</small>
                      ))}
                      <small className="tech-line">
                        <code>
                          {question.theory_clause_ids.join(" · ")} · {question.priority_review.issue_id} · {question.priority_review.status} · evidence: {question.evidence_required.knowledge_state}
                        </code>
                        {question.evidence_required.rationale ? ` ${question.evidence_required.rationale}` : ""}
                      </small>
                    </span>
                  </label>
                ))}
              </fieldset>
              <details>
                <summary>{t(`Tutte le domande (${preview.question_queue.length})`, `All questions (${preview.question_queue.length})`)}</summary>
                <ul>
                  {preview.question_queue.map((question) => (
                    <li key={question.question_id}>
                      {question.text} <TechToken>{question.predicate_id}</TechToken>
                    </li>
                  ))}
                </ul>
              </details>
              <div className="guided-artifacts">
                {preview.artifact_previews.map((artifact) => (
                  <button
                    type="button"
                    className="button secondary compact"
                    key={artifact.artifact_id}
                    aria-label={`${t("Scarica", "Download")} ${artifactLabel(language, artifact.kind)}`}
                    onClick={() => downloadProspectiveArtifact(artifact)}
                  >
                    <Download size={15} /> {t("Scarica", "Download")} {artifactLabel(language, artifact.kind)}
                  </button>
                ))}
              </div>
              {textField(t("Il tuo ruolo", "Your role"), actorRole, setActorRole, false, t("es. ricercatore, dottorando, PI", "e.g. researcher, PhD student, PI"))}
              <label className="acknowledge">
                <input
                  type="checkbox"
                  checked={reviewed}
                  onChange={(event) => setReviewed(event.target.checked)}
                />
                {t("Ho controllato questa anteprima così com’è", "I have checked this exact preview")}
              </label>
              <button
                type="button"
                className="button primary"
                disabled={!reviewFocusPredicate || !reviewed || !actorRole.trim() || busy}
                onClick={confirm}
              >
                {busy ? <LoaderCircle className="spin" size={18} /> : <Check size={18} />}
                {t("Conferma e calcola il risultato", "Confirm and compute the result")}
              </button>
            </section>
          )}
        </div>
      )}

      {error && (
        <div className="form-error" role="alert">
          <p>{error.message}</p>
          {error.inVivo && onOpenInVivo && (
            <button type="button" className="button compact" onClick={onOpenInVivo}>
              {language === "it" ? "Apri il piano in vivo" : "Open the in-vivo plan"}
            </button>
          )}
          {error.technical && (
            <TechnicalDetails language={language}>
              <p><code>{error.technical}</code></p>
            </TechnicalDetails>
          )}
        </div>
      )}
      <div className="guided-navigation">
        <button
          type="button"
          className="button secondary"
          disabled={step === 1 || busy}
          onClick={() => {
            setStep((current) => Math.max(1, current - 1));
            setPreview(undefined);
          }}
        >
          <ChevronLeft size={17} /> {t("Indietro", "Back")}
        </button>
        {step < 5 && (
          <button
            type="button"
            className="button primary"
            disabled={!stepComplete || busy}
            onClick={() => setStep((current) => Math.min(5, current + 1))}
          >
            {t("Continua", "Continue")} <ChevronRight size={17} />
          </button>
        )}
      </div>
    </section>
  );
}
