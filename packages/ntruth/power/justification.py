"""Giustificazione della numerosita in italiano e inglese (Markdown e testo).

Il testo riporta solo cio che l'utente ha dichiarato e cio che il modulo ha
calcolato: domanda, disegno e famiglia dichiarati, effetto e fonte (con
l'avviso di assunzione debole per le convenzioni di Cohen), alpha, coda,
potenza, allocazione, molteplicita, unita sperimentale (N conta unita
indipendenti), dropout (totale richiesto e totale da arruolare), tabella di
sensibilita, software e versione, avvertenza HANDOFF_ONLY e riferimenti.

I riferimenti sono una lista chiusa (``REFERENCES``); Browne 1995 compare solo
se e stata usata l'opzione conservativa sul pilota basata sul limite superiore
della SD. Nessuna affermazione su leggi nazionali: ARRIVE 2.0 e citato come
linea guida di reporting. Il testo non raccomanda alcun test statistico.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from pydantic import Field

import ntruth
from ntruth.power.errors import PowerBlockedError
from ntruth.power.messages import CONVENTIONS, BilingualText, blocked_message
from ntruth.power.modes import AnalysisMode, uses_groups
from ntruth.power.schema import PowerFamily, PowerMethod, Tail
from ntruth.power.simple import EffectSource, SimplePowerRequest, SimplePowerResult
from ntruth.schemas.core import FrozenModel

Language = Literal["it", "en"]
TextFormat = Literal["markdown", "text"]

#: Lista chiusa dei riferimenti ammessi (chiave -> citazione).
REFERENCES: dict[str, str] = {
    "cohen1988": (
        "Cohen, J. (1988). Statistical power analysis for the behavioral sciences "
        "(2nd ed.). Lawrence Erlbaum Associates."
    ),
    "faul2007": (
        "Faul, F., Erdfelder, E., Lang, A.-G., & Buchner, A. (2007). G*Power 3: A flexible "
        "statistical power analysis program for the social, behavioral, and biomedical "
        "sciences. Behavior Research Methods, 39, 175-191."
    ),
    "faul2009": (
        "Faul, F., Erdfelder, E., Buchner, A., & Lang, A.-G. (2009). Statistical power "
        "analyses using G*Power 3.1: Tests for correlation and regression analyses. "
        "Behavior Research Methods, 41, 1149-1160."
    ),
    "lakens2022": (
        "Lakens, D. (2022). Sample size justification. Collabra: Psychology, 8(1), 33267."
    ),
    "arrive2020": (
        "Percie du Sert, N., et al. (2020). The ARRIVE guidelines 2.0: Updated guidelines "
        "for reporting animal research. PLoS Biology, 18(7), e3000410."
    ),
    "lazic2018": (
        "Lazic, S. E., Clarke-Williams, C. J., & Munafò, M. R. (2018). What exactly is 'N' "
        "in cell culture and animal experiments? PLoS Biology, 16(4), e2005282."
    ),
    "browne1995": (
        "Browne, R. H. (1995). On the use of a pilot sample for sample size determination. "
        "Statistics in Medicine, 14, 1933-1940."
    ),
}

#: Famiglie per cui Faul et al. 2009 (correlazione e regressione) e pertinente.
_FAUL_2009_FAMILIES = frozenset(
    {
        PowerFamily.CORRELATION,
        PowerFamily.REGRESSION_OMNIBUS,
        PowerFamily.REGRESSION_INCREASE,
        PowerFamily.LOGISTIC_WALD,
        PowerFamily.POISSON_RATE,
    }
)


def _t(it: str, en: str) -> BilingualText:
    return BilingualText(it=it, en=en)


#: Nome leggibile della famiglia di calcolo (dichiarata, non scelta dal modulo).
FAMILY_LABELS: dict[PowerFamily, BilingualText] = {
    PowerFamily.T_ONE_SAMPLE: _t("t a un campione", "one-sample t"),
    PowerFamily.T_PAIRED: _t("t per dati appaiati", "paired t"),
    PowerFamily.T_TWO_SAMPLE: _t("t a due campioni indipendenti", "two independent samples t"),
    PowerFamily.Z_TWO_PROPORTIONS: _t(
        "due proporzioni indipendenti (z)", "two independent proportions (z)"
    ),
    PowerFamily.FISHER_OR_TWO_PROPORTIONS: _t(
        "due proporzioni indipendenti (arcoseno, h di Cohen)",
        "two independent proportions (arcsine, Cohen's h)",
    ),
    PowerFamily.ANOVA_ONEWAY: _t("ANOVA a una via, effetti fissi", "one-way fixed-effects ANOVA"),
    PowerFamily.ANOVA_FACTORIAL: _t(
        "ANOVA fattoriale, effetto principale o interazione",
        "factorial ANOVA, main effect or interaction",
    ),
    PowerFamily.ANCOVA: _t("ANCOVA a effetti fissi", "fixed-effects ANCOVA"),
    PowerFamily.RM_ANOVA_WITHIN: _t(
        "ANOVA a misure ripetute, fattore entro i soggetti",
        "repeated-measures ANOVA, within factor",
    ),
    PowerFamily.RM_ANOVA_BETWEEN: _t(
        "ANOVA a misure ripetute, fattore tra i gruppi",
        "repeated-measures ANOVA, between factor",
    ),
    PowerFamily.RM_ANOVA_INTERACTION: _t(
        "ANOVA a misure ripetute, interazione entro x tra",
        "repeated-measures ANOVA, within x between interaction",
    ),
    PowerFamily.REGRESSION_OMNIBUS: _t(
        "regressione multipla, R^2 diverso da 0", "multiple regression, R^2 different from 0"
    ),
    PowerFamily.REGRESSION_INCREASE: _t(
        "regressione multipla, incremento di R^2", "multiple regression, R^2 increase"
    ),
    PowerFamily.CHI2_GOF: _t("chi quadrato di bontà di adattamento", "chi-square goodness of fit"),
    PowerFamily.CHI2_CONTINGENCY: _t(
        "chi quadrato su tabella di contingenza", "chi-square contingency table"
    ),
    PowerFamily.BINOMIAL_EXACT: _t(
        "proporzione contro un valore fisso (binomiale esatto)",
        "proportion against a fixed value (exact binomial)",
    ),
    PowerFamily.MCNEMAR: _t("proporzioni appaiate (McNemar)", "paired proportions (McNemar)"),
    PowerFamily.LOGISTIC_WALD: _t(
        "regressione logistica, test di Wald", "logistic regression, Wald test"
    ),
    PowerFamily.POISSON_RATE: _t("rapporto tra tassi di Poisson", "ratio of Poisson rates"),
    PowerFamily.CORRELATION: _t(
        "correlazione di Pearson (normale bivariata)", "Pearson correlation (bivariate normal)"
    ),
    PowerFamily.WILCOXON_MANN_WHITNEY: _t(
        "Wilcoxon-Mann-Whitney (metodo A.R.E.)", "Wilcoxon-Mann-Whitney (A.R.E. method)"
    ),
    PowerFamily.WILCOXON_SIGNED_RANK: _t(
        "Wilcoxon per ranghi con segno (metodo A.R.E.)", "Wilcoxon signed-rank (A.R.E. method)"
    ),
    PowerFamily.LOGRANK: _t(
        "log-rank, sopravvivenza (eventi di Schoenfeld)",
        "log-rank, survival (Schoenfeld events)",
    ),
}

_SOURCE_LABELS: dict[EffectSource, BilingualText] = {
    EffectSource.DECLARED_SESOI: _t(
        "effetto minimo di interesse dichiarato (SESOI)",
        "declared smallest effect size of interest (SESOI)",
    ),
    EffectSource.PILOT: _t("studio pilota", "pilot study"),
    EffectSource.LITERATURE: _t("letteratura pubblicata", "published literature"),
    EffectSource.COHEN_CONVENTION: _t("convenzione di Cohen", "Cohen's convention"),
}

_MODE_LABELS: dict[AnalysisMode, BilingualText] = {
    AnalysisMode.A_PRIORI: _t("a priori (N richiesto)", "a priori (required N)"),
    AnalysisMode.POST_HOC: _t("post hoc (potenza con N dato)", "post hoc (power at a given N)"),
    AnalysisMode.SENSITIVITY: _t(
        "sensibilità (effetto minimo rilevabile con N dato)",
        "sensitivity (minimum detectable effect at a given N)",
    ),
    AnalysisMode.COMPROMISE: _t(
        "compromesso (alpha e beta dal rapporto q)", "compromise (alpha and beta from ratio q)"
    ),
}


class PilotAdjustment(StrEnum):
    """Opzione conservativa applicata a un effetto da studio pilota."""

    BROWNE_SD_UPPER_LIMIT = "BROWNE_SD_UPPER_LIMIT"
    D_CONFIDENCE_LOWER_LIMIT = "D_CONFIDENCE_LOWER_LIMIT"


class PilotNote(FrozenModel):
    """Dettagli dell'opzione conservativa sul pilota, se usata."""

    method: PilotAdjustment
    original_value: float = Field(gt=0)
    planning_value: float = Field(gt=0)
    confidence: float = Field(gt=0, lt=1)
    pilot_n: int | None = Field(default=None, ge=2)


class SampleSizeJustification(FrozenModel):
    """Giustificazione in due lingue e due formati; candidato HANDOFF_ONLY."""

    markdown_it: str
    markdown_en: str
    text_it: str
    text_en: str
    references: tuple[str, ...]
    software: str
    strategy: str = Field(default="HANDOFF_ONLY")
    scientific_validation_status: str = Field(default="not_performed")

    def render(self, language: Language = "it", fmt: TextFormat = "markdown") -> str:
        """Testo nella lingua e nel formato richiesti."""

        if fmt == "text":
            return self.text_en if language == "en" else self.text_it
        return self.markdown_en if language == "en" else self.markdown_it


# ---------------- Struttura del documento ----------------


@dataclass(frozen=True)
class _Section:
    title: str
    paragraphs: tuple[str, ...] = ()
    bullets: tuple[str, ...] = ()
    table: tuple[tuple[str, ...], ...] = ()  # prima riga = intestazione


def _fmt(value: float | None, digits: int = 4) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}g}"


def _pct(value: float) -> str:
    return f"{value * 100:.4g}%"


def _per_group(values: tuple[int, ...]) -> str:
    return ", ".join(str(item) for item in values) if values else "-"


def software_string() -> str:
    """Software e versione citati nel testo."""

    return f"N-Truth {ntruth.__version__} (ntruth.power)"


def _references(request: SimplePowerRequest, pilot: PilotNote | None) -> tuple[str, ...]:
    keys = ["cohen1988", "faul2007"]
    if request.family in _FAUL_2009_FAMILIES:
        keys.append("faul2009")
    keys.extend(["lakens2022", "arrive2020", "lazic2018"])
    if pilot is not None and pilot.method is PilotAdjustment.BROWNE_SD_UPPER_LIMIT:
        keys.append("browne1995")
    return tuple(REFERENCES[key] for key in keys)


def _design_lines(request: SimplePowerRequest, lang: Language) -> list[str]:
    it = lang == "it"
    names: dict[str, tuple[str, str]] = {
        "n_groups_k": ("gruppi (k)", "groups (k)"),
        "n_measurements_m": ("misure ripetute (m)", "repeated measurements (m)"),
        "rm_correlation": (
            "correlazione tra misure ripetute (rho)",
            "correlation among repeated measures (rho)",
        ),
        "nonsphericity_epsilon": (
            "correzione di non sfericità (epsilon)",
            "nonsphericity (epsilon)",
        ),
        "n_covariates": ("covariate", "covariates"),
        "n_predictors_p": ("predittori totali (p)", "total predictors (p)"),
        "n_tested_q": ("gradi di libertà o predittori testati (q)", "tested df or predictors (q)"),
        "chi2_df": ("gradi di libertà del chi quadrato", "chi-square degrees of freedom"),
        "p_baseline": ("proporzione di riferimento", "reference proportion"),
        "p_discordant": ("proporzione di coppie discordanti", "proportion of discordant pairs"),
        "base_rate": ("tasso di base", "base rate"),
        "exposure": ("esposizione per unità", "exposure per unit"),
        "r2_other": ("R^2 delle altre covariate", "R^2 of other covariates"),
        "event_probability": ("probabilità di evento", "event probability"),
        "parent_distribution": (
            "distribuzione di riferimento (A.R.E.)",
            "parent distribution (A.R.E.)",
        ),
    }
    lines: list[str] = []
    for field_name, (label_it, label_en) in names.items():
        value = getattr(request, field_name)
        if value is None:
            continue
        shown = value.value if isinstance(value, StrEnum) else _fmt(value)
        lines.append(f"{label_it if it else label_en}: {shown}")
    if request.family is PowerFamily.CORRELATION:
        lines.append(f"rho0: {_fmt(request.rho0)}")
        lines.append(
            ("metodo per la correlazione: " if it else "correlation method: ")
            + request.correlation_method.value
        )
    return lines


def _convention_key(request: SimplePowerRequest, result: SimplePowerResult) -> str | None:
    family = request.family
    if family is PowerFamily.CORRELATION:
        return (
            "CORRELATION_EXACT"
            if result.method == PowerMethod.EXACT_R_DISTRIBUTION.value
            else "CORRELATION_FISHER_Z"
        )
    by_family = {
        PowerFamily.ANCOVA: "ANCOVA",
        PowerFamily.RM_ANOVA_WITHIN: "RM_ANOVA",
        PowerFamily.RM_ANOVA_BETWEEN: "RM_ANOVA",
        PowerFamily.RM_ANOVA_INTERACTION: "RM_ANOVA",
        PowerFamily.WILCOXON_MANN_WHITNEY: "RANK_ARE",
        PowerFamily.WILCOXON_SIGNED_RANK: "RANK_ARE",
        PowerFamily.LOGRANK: "LOGRANK",
        PowerFamily.BINOMIAL_EXACT: "EXACT_BINOMIAL",
    }
    if family in by_family:
        return by_family[family]
    if result.method == PowerMethod.NORMAL_APPROXIMATION.value:
        return "NORMAL_APPROXIMATION"
    return None


def _effect_section(
    request: SimplePowerRequest,
    result: SimplePowerResult,
    pilot: PilotNote | None,
    lang: Language,
) -> _Section:
    it = lang == "it"
    scale = result.effect_scale or "-"
    source = _SOURCE_LABELS[request.effect_source].get(lang)
    paragraphs: list[str] = []
    if result.mode is AnalysisMode.SENSITIVITY:
        paragraphs.append(
            f"Effetto minimo rilevabile calcolato: {scale} = {_fmt(result.effect)}."
            if it
            else f"Computed minimum detectable effect: {scale} = {_fmt(result.effect)}."
        )
        if request.effect is not None:
            paragraphs.append(
                f"Effetto di riferimento dichiarato: {_fmt(request.effect)} (fonte: {source})."
                if it
                else f"Declared reference effect: {_fmt(request.effect)} (source: {source})."
            )
    else:
        paragraphs.append(
            f"Effetto pianificato: {scale} = {_fmt(result.effect)} (fonte: {source})."
            if it
            else f"Planned effect: {scale} = {_fmt(result.effect)} (source: {source})."
        )
    if result.alternative_value is not None:
        paragraphs.append(
            f"Valore sotto l'ipotesi alternativa: {_fmt(result.alternative_value)}."
            if it
            else f"Value under the alternative hypothesis: {_fmt(result.alternative_value)}."
        )
    if request.effect_rationale:
        paragraphs.append(
            (f"Motivazione dichiarata: {request.effect_rationale}")
            if it
            else (f"Declared rationale: {request.effect_rationale}")
        )
    elif request.effect is not None or result.mode is not AnalysisMode.SENSITIVITY:
        paragraphs.append(
            "Motivazione dell'effetto: non fornita (da documentare)."
            if it
            else "Rationale for the effect: not provided (to be documented)."
        )
    if request.effect_source is EffectSource.COHEN_CONVENTION and (
        request.effect is not None or result.mode is not AnalysisMode.SENSITIVITY
    ):
        paragraphs.append(
            "ATTENZIONE: assunzione di pianificazione debole. I valori convenzionali di Cohen "
            "(1988) non descrivono il sistema studiato; il calcolo va ripetuto con l'effetto "
            "minimo di interesse biologico appena disponibile."
            if it
            else "WARNING: weak planning assumption. Cohen's (1988) conventional values do not "
            "describe the system under study; repeat the calculation with the smallest effect of "
            "biological interest as soon as it is available."
        )
    if request.effect_source in {EffectSource.PILOT, EffectSource.LITERATURE}:
        paragraphs.append(
            "Gli effetti da studi pilota e dalla letteratura pubblicata tendono a essere "
            "sovrastimati (bias di pubblicazione, campioni piccoli); un N pianificato su di "
            "essi tende a essere troppo piccolo."
            if it
            else "Effects from pilot studies and the published literature tend to be inflated "
            "(publication bias, small samples); an N planned on them tends to be too small."
        )
    if pilot is not None:
        paragraphs.append(_pilot_paragraph(pilot, lang))
    title = "Effetto e sua fonte" if it else "Effect and its source"
    return _Section(title=title, paragraphs=tuple(paragraphs))


def _pilot_paragraph(pilot: PilotNote, lang: Language) -> str:
    conf = _pct(pilot.confidence)
    n_it = f" (pilota con n = {pilot.pilot_n})" if pilot.pilot_n else ""
    n_en = f" (pilot with n = {pilot.pilot_n})" if pilot.pilot_n else ""
    if pilot.method is PilotAdjustment.BROWNE_SD_UPPER_LIMIT:
        if lang == "it":
            return (
                "Opzione conservativa sul pilota: la deviazione standard del pilota "
                f"({_fmt(pilot.original_value)}) è sostituita dal suo limite superiore di "
                f"confidenza al {conf} basato sul chi quadrato ({_fmt(pilot.planning_value)})"
                f"{n_it}, come proposto da Browne (1995)."
            )
        return (
            f"Conservative pilot option: the pilot standard deviation ({_fmt(pilot.original_value)}) "
            f"is replaced by its {conf} chi-square upper confidence limit "
            f"({_fmt(pilot.planning_value)}){n_en}, as proposed by Browne (1995)."
        )
    if lang == "it":
        return (
            f"Opzione conservativa sul pilota: si pianifica sul limite inferiore dell'intervallo "
            f"di confidenza al {conf} di d (da {_fmt(pilot.original_value)} a "
            f"{_fmt(pilot.planning_value)}){n_it}, ottenuto invertendo la t non centrale."
        )
    return (
        f"Conservative pilot option: planning uses the lower limit of the {conf} confidence "
        f"interval for d (from {_fmt(pilot.original_value)} to {_fmt(pilot.planning_value)})"
        f"{n_en}, obtained by inverting the noncentral t distribution."
    )


def _error_section(
    request: SimplePowerRequest, result: SimplePowerResult, lang: Language
) -> _Section:
    it = lang == "it"
    tail = {
        Tail.TWO_SIDED: ("bilaterale", "two-sided"),
        Tail.ONE_SIDED: ("unilaterale", "one-sided"),
    }[request.tail]
    bullets: list[str] = []
    if result.mode is AnalysisMode.COMPROMISE:
        bullets.append(
            (
                f"rapporto q = beta/alpha: {_fmt(request.q_ratio)}; alpha calcolato: "
                f"{_fmt(result.alpha)}; beta calcolato: {_fmt(result.beta)}"
            )
            if it
            else (
                f"ratio q = beta/alpha: {_fmt(request.q_ratio)}; computed alpha: "
                f"{_fmt(result.alpha)}; computed beta: {_fmt(result.beta)}"
            )
        )
    else:
        bullets.append(f"alpha: {_fmt(request.alpha)}")
    bullets.append(("coda: " if it else "tail: ") + (tail[0] if it else tail[1]))
    if result.mode in {AnalysisMode.A_PRIORI, AnalysisMode.SENSITIVITY}:
        bullets.append(
            (
                f"potenza richiesta: {_fmt(result.target_power)}; potenza ottenuta: "
                f"{_fmt(result.achieved_power)}"
            )
            if it
            else (
                f"target power: {_fmt(result.target_power)}; achieved power: "
                f"{_fmt(result.achieved_power)}"
            )
        )
    else:
        bullets.append(
            f"potenza calcolata: {_fmt(result.achieved_power)}"
            if it
            else f"computed power: {_fmt(result.achieved_power)}"
        )
    bullets.append(
        f"allocazione n2/n1: {_fmt(request.allocation_ratio)}"
        if it
        else f"allocation n2/n1: {_fmt(request.allocation_ratio)}"
    )
    if result.mode is AnalysisMode.COMPROMISE:
        bullets.append(
            "molteplicità: non applicata (nel compromesso alpha è calcolato)"
            if it
            else "multiplicity: not applied (alpha is computed in compromise mode)"
        )
    elif request.multiplicity_m > 1:
        bullets.append(
            (
                f"molteplicità: {request.multiplicity_m} confronti, correzione di Bonferroni, "
                f"alpha per confronto {_fmt(result.alpha_effective)}"
            )
            if it
            else (
                f"multiplicity: {request.multiplicity_m} comparisons, Bonferroni correction, "
                f"per-comparison alpha {_fmt(result.alpha_effective)}"
            )
        )
    else:
        bullets.append(
            "molteplicità: un solo confronto primario (nessuna correzione)"
            if it
            else "multiplicity: one primary comparison (no correction)"
        )
    if result.actual_alpha is not None:
        bullets.append(
            f"alpha effettiva del test discreto: {_fmt(result.actual_alpha)}"
            if it
            else f"actual alpha of the discrete test: {_fmt(result.actual_alpha)}"
        )
    title = (
        "Errori, potenza, allocazione, molteplicità"
        if it
        else ("Error rates, power, allocation, multiplicity")
    )
    return _Section(title=title, bullets=tuple(bullets))


def _units_section(
    request: SimplePowerRequest, result: SimplePowerResult, lang: Language
) -> _Section:
    it = lang == "it"
    unit = request.experimental_unit
    total = result.required_total_eu
    enrol = result.required_total_with_dropout
    per_group = _per_group(result.required_per_group)
    grouped = uses_groups(request.family) and bool(result.required_per_group)
    g_it = f" ({per_group} per gruppo)" if grouped else ""
    g_en = f" ({per_group} per group)" if grouped else ""
    dropout = _pct(request.dropout)
    if it:
        paragraphs = [
            f"Unità sperimentale: {unit}. Il trattamento è assegnato in modo indipendente a "
            "ciascuna unità (dichiarato dall'utente); N conta unità sperimentali indipendenti, "
            "non misure ripetute, campioni tecnici o cellule della stessa unità (Lazic et al., "
            "2018).",
            f"N analizzabile richiesto: {total}{g_it}."
            if result.mode is AnalysisMode.A_PRIORI
            else f"N analizzabile considerato: {total}{g_it}.",
            f"Dropout atteso: {dropout}. Totale da arruolare: {enrol} "
            "(arrotondato per eccesso: N / (1 - dropout)).",
        ]
    else:
        paragraphs = [
            f"Experimental unit: {unit}. The treatment is assigned independently to each unit "
            "(declared by the user); N counts independent experimental units, not repeated "
            "measurements, technical samples or cells from the same unit (Lazic et al., 2018).",
            f"Required analysable N: {total}{g_en}."
            if result.mode is AnalysisMode.A_PRIORI
            else f"Analysable N considered: {total}{g_en}.",
            f"Expected dropout: {dropout}. Total to enrol: {enrol} "
            "(rounded up: N / (1 - dropout)).",
        ]
    if result.required_events is not None:
        paragraphs.append(
            f"Eventi richiesti (Schoenfeld): {result.required_events}."
            if it
            else f"Required events (Schoenfeld): {result.required_events}."
        )
    title = "Unità sperimentale e dropout" if it else "Experimental unit and dropout"
    return _Section(title=title, paragraphs=tuple(paragraphs))


def _sensitivity_section(result: SimplePowerResult, lang: Language) -> _Section:
    it = lang == "it"
    scale = result.effect_scale or "effect"
    header = (
        (scale, "potenza", "N analizzabile", "per gruppo", "da arruolare")
        if it
        else (scale, "power", "analysable N", "per group", "to enrol")
    )
    rows = tuple(
        (
            _fmt(row.effect),
            f"{row.power:.3f}",
            str(row.n_total),
            _per_group(row.n_per_group),
            str(row.n_with_dropout),
        )
        for row in result.sensitivity_table
    )
    if result.mode is AnalysisMode.A_PRIORI:
        note = (
            "N ricalcolato per effetti diversi da quello pianificato (stessa potenza e alpha)."
            if it
            else "N recomputed for effects other than the planned one (same power and alpha)."
        )
    elif result.mode is AnalysisMode.SENSITIVITY:
        note = (
            "Effetto minimo rilevabile con lo stesso N per diversi livelli di potenza."
            if it
            else "Minimum detectable effect at the same N for several power levels."
        )
    else:
        note = (
            "Potenza con lo stesso N per effetti diversi."
            if it
            else "Power at the same N for different effects."
        )
    if not rows:
        return _Section(
            title="Tabella di sensibilità" if it else "Sensitivity table",
            paragraphs=(
                "Non disponibile per questa modalità." if it else "Not available for this mode.",
            ),
        )
    return _Section(
        title="Tabella di sensibilità" if it else "Sensitivity table",
        paragraphs=(note,),
        table=(header, *rows),
    )


def _build_sections(
    request: SimplePowerRequest,
    result: SimplePowerResult,
    question: str | None,
    pilot: PilotNote | None,
    lang: Language,
) -> list[_Section]:
    it = lang == "it"
    family = FAMILY_LABELS[request.family].get(lang)
    sections: list[_Section] = []
    asked = question or request.question
    sections.append(
        _Section(
            title="Domanda" if it else "Question",
            paragraphs=(
                asked
                or (
                    "Domanda di ricerca non indicata (da completare)."
                    if it
                    else "Research question not given (to be completed)."
                ),
            ),
        )
    )
    design_bullets = [
        (
            "famiglia di calcolo dichiarata dall'utente: "
            if it
            else "calculation family declared by the user: "
        )
        + f"{family} ({request.family.value})",
        ("modalità: " if it else "mode: ") + _MODE_LABELS[result.mode].get(lang),
        ("metodo numerico: " if it else "numerical method: ") + (result.method or "-"),
        *_design_lines(request, lang),
    ]
    if result.noncentrality is not None:
        design_bullets.append(
            (
                f"parametro di non centralità: {_fmt(result.noncentrality)}; valore critico: "
                f"{_fmt(result.critical_value)}; gradi di libertà: "
                f"{', '.join(_fmt(df) for df in result.degrees_of_freedom) or '-'}"
            )
            if it
            else (
                f"noncentrality parameter: {_fmt(result.noncentrality)}; critical value: "
                f"{_fmt(result.critical_value)}; degrees of freedom: "
                f"{', '.join(_fmt(df) for df in result.degrees_of_freedom) or '-'}"
            )
        )
    convention = _convention_key(request, result)
    paragraphs = [
        (
            "Il modulo non sceglie né raccomanda il test statistico: la famiglia di calcolo "
            "è quella dichiarata dall'utente."
        )
        if it
        else (
            "The module does not choose or recommend the statistical test: the calculation "
            "family is the one declared by the user."
        )
    ]
    if convention is not None:
        paragraphs.append(
            ("Convenzione: " if it else "Convention: ") + CONVENTIONS[convention].get(lang)
        )
    sections.append(
        _Section(
            title="Disegno e famiglia dichiarati" if it else "Declared design and family",
            paragraphs=tuple(paragraphs),
            bullets=tuple(design_bullets),
        )
    )
    sections.append(_effect_section(request, result, pilot, lang))
    sections.append(_error_section(request, result, lang))
    sections.append(_units_section(request, result, lang))
    sections.append(_sensitivity_section(result, lang))
    sections.append(
        _Section(
            title="Software",
            paragraphs=(
                (
                    f"{software_string()}; calcolo deterministico senza simulazione, con la "
                    "parametrizzazione di G*Power 3.1 (Faul et al., 2007) dove applicabile."
                )
                if it
                else (
                    f"{software_string()}; deterministic calculation without simulation, using "
                    "the G*Power 3.1 parameterisation (Faul et al., 2007) where applicable."
                ),
            ),
        )
    )
    sections.append(
        _Section(
            title="Avvertenza" if it else "Disclaimer",
            paragraphs=(
                (
                    "Risultato da confermare con un biostatistico: N-Truth non raccomanda test "
                    "statistici e la validità scientifica del piano non è stata verificata "
                    "(codici di tracciabilità: strategy = HANDOFF_ONLY, "
                    "scientific_validation_status = not_performed). La struttura segue le "
                    "indicazioni di Lakens (2022) e la voce sulla dimensione del campione delle "
                    "linee guida di reporting ARRIVE 2.0."
                )
                if it
                else (
                    "Candidate result (HANDOFF_ONLY): no statistical test is recommended and the "
                    "scientific validity of the plan has not been verified "
                    "(scientific_validation_status = not_performed). The plan must be confirmed "
                    "by a biostatistician. The structure follows Lakens (2022) and the sample "
                    "size item of the ARRIVE 2.0 reporting guidelines."
                ),
            ),
        )
    )
    return sections


def _render_markdown(
    title: str, sections: list[_Section], refs: tuple[str, ...], lang: Language
) -> str:
    lines = [f"# {title}", ""]
    for section in sections:
        lines.extend([f"## {section.title}", ""])
        for paragraph in section.paragraphs:
            lines.extend([paragraph, ""])
        if section.bullets:
            lines.extend(f"- {bullet}" for bullet in section.bullets)
            lines.append("")
        if section.table:
            header, *rows = section.table
            lines.append("| " + " | ".join(header) + " |")
            lines.append("|" + "|".join("---" for _ in header) + "|")
            lines.extend("| " + " | ".join(row) + " |" for row in rows)
            lines.append("")
    lines.extend(["## " + ("Riferimenti" if lang == "it" else "References"), ""])
    lines.extend(f"- {ref}" for ref in refs)
    return "\n".join(lines).rstrip() + "\n"


def _render_text(
    title: str, sections: list[_Section], refs: tuple[str, ...], lang: Language
) -> str:
    lines = [title.upper(), ""]
    for section in sections:
        lines.extend([section.title.upper(), ""])
        for paragraph in section.paragraphs:
            lines.extend([paragraph, ""])
        if section.bullets:
            lines.extend(f"* {bullet}" for bullet in section.bullets)
            lines.append("")
        if section.table:
            widths = [
                max(len(row[i]) for row in section.table) for i in range(len(section.table[0]))
            ]
            for row in section.table:
                lines.append(
                    "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
                )
            lines.append("")
    lines.extend([("Riferimenti" if lang == "it" else "References").upper(), ""])
    lines.extend(f"* {ref}" for ref in refs)
    return "\n".join(lines).rstrip() + "\n"


def build_justification(
    request: SimplePowerRequest,
    result: SimplePowerResult,
    *,
    question: str | None = None,
    pilot: PilotNote | None = None,
) -> SampleSizeJustification:
    """Giustificazione IT/EN in Markdown e testo; solo per risultati emessi.

    Un risultato bloccato non produce una giustificazione: si solleva
    ``PowerBlockedError`` con lo stesso codice, e il messaggio semplice resta
    quello di ``messages.blocked_message``.
    """

    if not result.ok or result.required_total_eu is None:
        code = result.blocked.code if result.blocked is not None else "computation_failed"
        raise PowerBlockedError(code, blocked_message(code).it)
    if pilot is not None and request.effect_source is not EffectSource.PILOT:
        raise PowerBlockedError(
            "invalid_input", "opzione conservativa sul pilota con fonte dell'effetto non PILOT"
        )
    refs = _references(request, pilot)
    out: dict[str, str] = {}
    for lang in ("it", "en"):
        language: Language = "it" if lang == "it" else "en"
        title = (
            "Giustificazione della numerosità campionaria"
            if language == "it"
            else "Sample size justification"
        )
        sections = _build_sections(request, result, question, pilot, language)
        out[f"markdown_{lang}"] = _render_markdown(title, sections, refs, language)
        out[f"text_{lang}"] = _render_text(title, sections, refs, language)
    return SampleSizeJustification(references=refs, software=software_string(), **out)


__all__ = [
    "FAMILY_LABELS",
    "REFERENCES",
    "PilotAdjustment",
    "PilotNote",
    "SampleSizeJustification",
    "build_justification",
    "software_string",
]
