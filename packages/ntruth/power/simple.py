"""Facciata semplice per UI e CLI: una richiesta tipizzata senza ID interni.

L'utente dichiara famiglia, modalita, coda, alpha, potenza, effetto con la sua
fonte, N o allocazione, dropout, molteplicita, l'etichetta dell'unita
sperimentale (es. "topo") e risponde si/no alla domanda "il trattamento e
assegnato in modo indipendente a ciascuna unita?". Gli ID interni sono derivati
in modo deterministico (sha256 della richiesta canonica).

Le richieste a priori passano da ``build_power_plan``: EU gate, SESOI e
applicability gate restano quelli del planner. Le altre modalita passano dagli
stessi gate (``preflight_gates``) prima del calcolo. Con risposta "no" alla
domanda sull'assegnazione nessun evento di assegnazione viene creato: il gate EU
nega il calcolo e l'utente riceve un messaggio semplice in italiano e inglese.
Gli errori dei gate e del calcolo non escono come eccezioni: il risultato ha
``ok = False`` e ``blocked`` con codice e messaggio.
"""

from __future__ import annotations

import hashlib
import json
import math
from enum import StrEnum
from typing import Any, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from ntruth.power import calculator as calc
from ntruth.power import families_extra as fx
from ntruth.power import messages as msg
from ntruth.power.curves import (
    MAX_CURVE_POINTS,
    CurveAxis,
    PowerCurve,
    power_curve_by_effect,
    power_curve_by_n,
)
from ntruth.power.errors import PowerBlockedError, PowerComputationError
from ntruth.power.messages import BilingualText
from ntruth.power.modes import (
    AnalysisMode,
    EffectDirection,
    ModeResult,
    PowerDesign,
    compromise,
    is_directional,
    post_hoc,
    sensitivity,
    uses_groups,
)
from ntruth.power.planner import build_power_plan, effect_scale_for, preflight_gates
from ntruth.power.schema import (
    EndpointType,
    PowerAssumption,
    PowerFamily,
    PowerPlanCandidate,
    PowerPlanInput,
    SesoiRecord,
    SesoiSource,
    Tail,
)
from ntruth.schemas.core import FrozenModel
from ntruth.schemas.factor_role import ContrastType, FactorRole


class EffectSource(StrEnum):
    """Da dove viene l'effetto dichiarato."""

    DECLARED_SESOI = "DECLARED_SESOI"
    PILOT = "PILOT"
    LITERATURE = "LITERATURE"
    COHEN_CONVENTION = "COHEN_CONVENTION"


#: Fonte semplice -> fonte SESOI del planner (precedenza in ``sesoi.py``).
SOURCE_TO_SESOI: dict[EffectSource, SesoiSource] = {
    EffectSource.DECLARED_SESOI: SesoiSource.DECLARED_SESOI,
    EffectSource.PILOT: SesoiSource.EXTERNAL_PILOT,
    EffectSource.LITERATURE: SesoiSource.PUBLISHED_ESTIMATE,
    EffectSource.COHEN_CONVENTION: SesoiSource.CONVENTIONAL_COHEN,
}

#: Nomi brevi accettati per la famiglia (CLI e UI), oltre ai nomi canonici.
FAMILY_ALIASES: dict[str, PowerFamily] = {
    "t1": PowerFamily.T_ONE_SAMPLE,
    "one-sample": PowerFamily.T_ONE_SAMPLE,
    "paired": PowerFamily.T_PAIRED,
    "t-paired": PowerFamily.T_PAIRED,
    "t2": PowerFamily.T_TWO_SAMPLE,
    "two-sample": PowerFamily.T_TWO_SAMPLE,
    "props": PowerFamily.Z_TWO_PROPORTIONS,
    "two-proportions": PowerFamily.Z_TWO_PROPORTIONS,
    "fisher": PowerFamily.FISHER_OR_TWO_PROPORTIONS,
    "anova": PowerFamily.ANOVA_ONEWAY,
    "anova1": PowerFamily.ANOVA_ONEWAY,
    "factorial": PowerFamily.ANOVA_FACTORIAL,
    "ancova": PowerFamily.ANCOVA,
    "rm-within": PowerFamily.RM_ANOVA_WITHIN,
    "rm-between": PowerFamily.RM_ANOVA_BETWEEN,
    "rm-interaction": PowerFamily.RM_ANOVA_INTERACTION,
    "regression": PowerFamily.REGRESSION_OMNIBUS,
    "r2-increase": PowerFamily.REGRESSION_INCREASE,
    "chi2-gof": PowerFamily.CHI2_GOF,
    "chi2-table": PowerFamily.CHI2_CONTINGENCY,
    "binomial": PowerFamily.BINOMIAL_EXACT,
    "mcnemar": PowerFamily.MCNEMAR,
    "logistic": PowerFamily.LOGISTIC_WALD,
    "poisson": PowerFamily.POISSON_RATE,
    "correlation": PowerFamily.CORRELATION,
    "wmw": PowerFamily.WILCOXON_MANN_WHITNEY,
    "mann-whitney": PowerFamily.WILCOXON_MANN_WHITNEY,
    "signed-rank": PowerFamily.WILCOXON_SIGNED_RANK,
    "logrank": PowerFamily.LOGRANK,
}

#: Tipo di esito implicito per famiglia, se l'utente non lo dichiara.
DEFAULT_OUTCOME: dict[PowerFamily, EndpointType] = {
    PowerFamily.Z_TWO_PROPORTIONS: EndpointType.BINARY,
    PowerFamily.FISHER_OR_TWO_PROPORTIONS: EndpointType.BINARY,
    PowerFamily.BINOMIAL_EXACT: EndpointType.BINARY,
    PowerFamily.MCNEMAR: EndpointType.BINARY,
    PowerFamily.LOGISTIC_WALD: EndpointType.BINARY,
    PowerFamily.CHI2_GOF: EndpointType.CATEGORICAL,
    PowerFamily.CHI2_CONTINGENCY: EndpointType.CATEGORICAL,
    PowerFamily.POISSON_RATE: EndpointType.COUNT,
    PowerFamily.LOGRANK: EndpointType.TIME_TO_EVENT,
}

#: Famiglie con piu misure sulla stessa unita (dichiarate come misure ripetute).
_REPEATED_FAMILIES: frozenset[PowerFamily] = frozenset(
    {
        PowerFamily.T_PAIRED,
        PowerFamily.MCNEMAR,
        PowerFamily.WILCOXON_SIGNED_RANK,
        PowerFamily.RM_ANOVA_WITHIN,
        PowerFamily.RM_ANOVA_BETWEEN,
        PowerFamily.RM_ANOVA_INTERACTION,
    }
)

#: Campi di disegno obbligatori per famiglia.
_REQUIRED_DESIGN: dict[PowerFamily, tuple[str, ...]] = {
    PowerFamily.Z_TWO_PROPORTIONS: ("p_baseline",),
    PowerFamily.FISHER_OR_TWO_PROPORTIONS: ("p_baseline",),
    PowerFamily.ANOVA_ONEWAY: ("n_groups_k",),
    PowerFamily.ANOVA_FACTORIAL: ("n_groups_k", "n_tested_q"),
    PowerFamily.ANCOVA: ("n_groups_k", "n_covariates"),
    PowerFamily.RM_ANOVA_WITHIN: ("n_measurements_m", "rm_correlation"),
    PowerFamily.RM_ANOVA_BETWEEN: ("n_groups_k", "n_measurements_m", "rm_correlation"),
    PowerFamily.RM_ANOVA_INTERACTION: ("n_groups_k", "n_measurements_m", "rm_correlation"),
    PowerFamily.REGRESSION_OMNIBUS: ("n_predictors_p",),
    PowerFamily.REGRESSION_INCREASE: ("n_predictors_p", "n_tested_q"),
    PowerFamily.CHI2_GOF: ("chi2_df",),
    PowerFamily.CHI2_CONTINGENCY: ("chi2_df",),
    PowerFamily.BINOMIAL_EXACT: ("p_baseline",),
    PowerFamily.MCNEMAR: ("p_discordant",),
    PowerFamily.LOGISTIC_WALD: ("p_baseline",),
    PowerFamily.POISSON_RATE: ("base_rate", "exposure"),
    PowerFamily.LOGRANK: ("event_probability",),
}

_PROPORTION_FAMILIES = frozenset(
    {
        PowerFamily.Z_TWO_PROPORTIONS,
        PowerFamily.FISHER_OR_TWO_PROPORTIONS,
        PowerFamily.BINOMIAL_EXACT,
    }
)


class SimplePowerRequest(FrozenModel):
    """Richiesta semplice: nessun ID interno, solo dichiarazioni dell'utente.

    ``effect`` e sulla scala della famiglia (d, dz, f, f2, w; differenza di
    proporzioni o di rho; OR/RR/HR per i rapporti). Per proporzioni e
    correlazione si possono dare invece ``p_alternative`` o ``rho1``.
    ``n_total``/``n_per_group`` sono unita analizzabili (post hoc,
    sensitivity, compromesso).
    """

    family: PowerFamily
    mode: AnalysisMode = AnalysisMode.A_PRIORI
    tail: Tail = Tail.TWO_SIDED
    alpha: float = Field(default=0.05, gt=0, lt=1)
    power: float | None = Field(default=0.8, gt=0, lt=1)
    effect: float | None = Field(default=None, gt=0, le=1000)
    effect_source: EffectSource = EffectSource.COHEN_CONVENTION
    effect_rationale: str | None = Field(default=None, min_length=8, max_length=4000)
    direction: EffectDirection | None = None
    p_baseline: float | None = Field(default=None, gt=0, lt=1)
    p_alternative: float | None = Field(default=None, gt=0, lt=1)
    rho0: float = Field(default=0.0, ge=-fx.MAX_ABS_RHO, le=fx.MAX_ABS_RHO)
    rho1: float | None = Field(default=None, ge=-fx.MAX_ABS_RHO, le=fx.MAX_ABS_RHO)
    correlation_method: fx.CorrelationMethod = fx.CorrelationMethod.EXACT
    n_groups_k: int | None = Field(default=None, ge=1, le=1000)
    n_predictors_p: int | None = Field(default=None, ge=1, le=1000)
    n_tested_q: int | None = Field(default=None, ge=1, le=1000)
    chi2_df: int | None = Field(default=None, ge=1, le=10_000)
    n_covariates: int | None = Field(default=None, ge=0, le=1000)
    n_measurements_m: int | None = Field(default=None, ge=2, le=1000)
    rm_correlation: float | None = Field(default=None, gt=-1, lt=1)
    nonsphericity_epsilon: float | None = Field(default=None, gt=0, le=1)
    parent_distribution: fx.ParentDistribution | None = None
    p_discordant: float | None = Field(default=None, gt=0, lt=1)
    base_rate: float | None = Field(default=None, gt=0, le=1e6)
    exposure: float | None = Field(default=None, gt=0, le=1e9)
    r2_other: float | None = Field(default=None, ge=0, lt=1)
    event_probability: float | None = Field(default=None, gt=0, le=1)
    n_total: int | None = Field(default=None, ge=1, le=10_000_000)
    n_per_group: tuple[int, ...] | None = Field(default=None, min_length=1, max_length=1000)
    allocation_ratio: float = Field(default=1.0, ge=0.01, le=100)
    dropout: float = Field(default=0.0, ge=0, lt=1)
    multiplicity_m: int = Field(default=1, ge=1, le=1_000_000)
    q_ratio: float | None = Field(default=None, gt=0, le=1e6)
    experimental_unit: str = Field(default="experimental unit", min_length=1, max_length=200)
    treatment_assigned_independently: bool
    outcome_type: EndpointType | None = None
    question: str | None = Field(default=None, max_length=2000)
    language: Literal["it", "en"] = "it"

    @field_validator("family", mode="before")
    @classmethod
    def _family_alias(cls, value: Any) -> Any:
        if isinstance(value, str):
            key = value.strip()
            alias = FAMILY_ALIASES.get(key.lower())
            if alias is not None:
                return alias
            return key.upper()
        return value

    @model_validator(mode="after")
    def _coherent(self) -> Self:
        if self.n_per_group is not None and any(n < 1 for n in self.n_per_group):
            raise ValueError("n_per_group deve contenere interi >= 1")
        if self.p_alternative is not None and self.p_baseline is None:
            raise ValueError("p_alternative richiede p_baseline")
        if self.p_alternative is not None and self.p_alternative == self.p_baseline:
            raise ValueError("p_alternative uguale a p_baseline: effetto nullo")
        if self.rho1 is not None and self.rho1 == self.rho0:
            raise ValueError("rho1 uguale a rho0: effetto nullo")
        return self


class BlockedReason(FrozenModel):
    """Motivo semplice per cui il calcolo non e stato emesso."""

    code: str = Field(min_length=1, max_length=64)
    message: BilingualText
    missing_fields: tuple[str, ...] = ()


class SimpleSensitivityRow(FrozenModel):
    """Riga della tabella di sensibilita mostrata all'utente."""

    effect: float
    power: float = Field(ge=0, le=1)
    n_total: int = Field(gt=0)
    n_per_group: tuple[int, ...] = ()
    n_with_dropout: int = Field(gt=0)


class SimplePowerResult(FrozenModel):
    """Esito della facciata: numeri principali in evidenza, candidato HANDOFF_ONLY."""

    ok: bool
    mode: AnalysisMode
    family: PowerFamily
    blocked: BlockedReason | None = None
    required_total_eu: int | None = Field(default=None, gt=0)
    required_per_group: tuple[int, ...] = ()
    required_total_with_dropout: int | None = Field(default=None, gt=0)
    experimental_unit: str
    achieved_power: float | None = Field(default=None, ge=0, le=1)
    target_power: float | None = None
    effect: float | None = None
    effect_scale: str | None = None
    alternative_value: float | None = None
    alpha: float | None = None
    alpha_effective: float | None = None
    beta: float | None = None
    method: str | None = None
    noncentrality: float | None = None
    critical_value: float | None = None
    degrees_of_freedom: tuple[float, ...] = ()
    actual_alpha: float | None = None
    required_events: int | None = None
    expected_events: float | None = None
    summary: BilingualText | None = None
    warnings: tuple[BilingualText, ...] = ()
    assumptions: tuple[PowerAssumption, ...] = ()
    sensitivity_table: tuple[SimpleSensitivityRow, ...] = ()
    plan: PowerPlanCandidate | None = None
    mode_result: ModeResult | None = None
    request_digest: str = Field(min_length=12, max_length=64)
    strategy: str = Field(default="HANDOFF_ONLY")
    scientific_validation_status: str = Field(default="not_performed")
    input_mode: str = Field(default="HUMAN_DECLARED_SIMPLE")


# ---------------- Helper ----------------


def request_digest(request: SimplePowerRequest) -> str:
    """sha256 della richiesta canonica (senza la lingua): base degli ID interni."""

    payload = request.model_dump(mode="json", exclude={"language"})
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _design(request: SimplePowerRequest) -> PowerDesign:
    return PowerDesign(
        n_groups_k=request.n_groups_k,
        n_predictors_p=request.n_predictors_p,
        n_tested_q=request.n_tested_q,
        chi2_df=request.chi2_df,
        n_covariates=request.n_covariates,
        n_measurements_m=request.n_measurements_m,
        rm_correlation=request.rm_correlation,
        nonsphericity_epsilon=request.nonsphericity_epsilon,
        parent_distribution=request.parent_distribution,
        p_baseline=request.p_baseline,
        p_discordant=request.p_discordant,
        base_rate=request.base_rate,
        exposure=request.exposure,
        r2_other=request.r2_other,
        rho0=request.rho0,
        correlation_method=request.correlation_method,
        event_probability=request.event_probability,
        allocation_ratio=request.allocation_ratio,
        direction=_resolved_direction(request),
    )


def _resolved_direction(request: SimplePowerRequest) -> EffectDirection | None:
    if request.p_alternative is not None and request.p_baseline is not None:
        return (
            EffectDirection.INCREASE
            if request.p_alternative > request.p_baseline
            else EffectDirection.DECREASE
        )
    if request.rho1 is not None:
        return EffectDirection.INCREASE if request.rho1 > request.rho0 else EffectDirection.DECREASE
    return request.direction


def _resolved_effect(request: SimplePowerRequest) -> float | None:
    """Effetto sulla scala della famiglia, anche da ``p_alternative``/``rho1``."""

    family = request.family
    if family in _PROPORTION_FAMILIES and request.p_alternative is not None:
        assert request.p_baseline is not None
        return abs(request.p_alternative - request.p_baseline)
    if family is PowerFamily.CORRELATION and request.rho1 is not None:
        return abs(request.rho1 - request.rho0)
    return request.effect


def _signed(request: SimplePowerRequest) -> float:
    direction = _resolved_direction(request)
    return -1.0 if direction is EffectDirection.DECREASE else 1.0


def _outcome_type(request: SimplePowerRequest) -> EndpointType:
    if request.outcome_type is not None:
        return request.outcome_type
    return DEFAULT_OUTCOME.get(request.family, EndpointType.CONTINUOUS)


def _missing_inputs(request: SimplePowerRequest, effect: float | None) -> BlockedReason | None:
    missing = [
        name for name in _REQUIRED_DESIGN.get(request.family, ()) if getattr(request, name) is None
    ]
    if missing:
        return _blocked("missing_design", tuple(missing))
    mode = request.mode
    if mode is not AnalysisMode.SENSITIVITY and effect is None:
        return _blocked("missing_effect", ("effect",))
    if _rationale_missing(request, effect):
        return _blocked("missing_rationale", ("effect_rationale",))
    if mode in {AnalysisMode.A_PRIORI, AnalysisMode.SENSITIVITY} and request.power is None:
        return _blocked("missing_target_power", ("power",))
    if (
        mode is not AnalysisMode.A_PRIORI
        and request.n_total is None
        and request.n_per_group is None
    ):
        return _blocked("missing_sample_size", ("n_total", "n_per_group"))
    if mode is AnalysisMode.COMPROMISE and request.q_ratio is None:
        return _blocked("missing_q_ratio", ("q_ratio",))
    return None


def _rationale_missing(request: SimplePowerRequest, effect: float | None) -> bool:
    """SESOI, pilota e letteratura richiedono una motivazione; Cohen e gia segnalato debole."""

    return (
        effect is not None
        and request.effect_source is not EffectSource.COHEN_CONVENTION
        and request.effect_rationale is None
    )


def _blocked(code: str, missing: tuple[str, ...] = ()) -> BlockedReason:
    return BlockedReason(code=code, message=msg.blocked_message(code), missing_fields=missing)


def _source_warnings(request: SimplePowerRequest, effect: float | None) -> list[BilingualText]:
    if effect is None:
        return []
    warnings: list[BilingualText] = []
    if request.effect_source is EffectSource.COHEN_CONVENTION:
        warnings.append(msg.COHEN_WEAK)
    if request.effect_source in {EffectSource.PILOT, EffectSource.LITERATURE}:
        warnings.append(msg.INFLATED_SOURCE)
    if request.effect_rationale is None:
        warnings.append(msg.MISSING_RATIONALE)
    return warnings


def _sesoi(request: SimplePowerRequest, value: float, digest: str) -> SesoiRecord:
    """SESOI per i gate del planner; il testo automatico vale solo per Cohen.

    Con fonte SESOI dichiarata, pilota o letteratura la motivazione e
    obbligatoria (il controllo fail-closed di ``require_sesoi`` resta efficace).
    """

    rationale = request.effect_rationale
    if rationale is None:
        if request.effect_source is not EffectSource.COHEN_CONVENTION:
            raise PowerBlockedError(
                "missing_rationale", "Motivazione dell'effetto mancante per la fonte dichiarata."
            )
        rationale = (
            "Convenzione di Cohen dichiarata nell'input semplificato: assunzione di "
            "pianificazione debole, motivazione biologica non fornita."
        )
    return SesoiRecord(
        source=SOURCE_TO_SESOI[request.effect_source],
        value=value,
        effect_scale=effect_scale_for(request.family),
        endpoint_id=f"endpoint-{digest[:12]}",
        contrast_id=f"contrast-{digest[:12]}",
        rationale=rationale,
    )


def _assignment(request: SimplePowerRequest, digest: str) -> tuple[str | None, str | None]:
    """(assignment_event_id, exposure_cluster): mai un evento se la risposta e no."""

    if request.treatment_assigned_independently:
        return f"simple-assign-{digest[:16]}", None
    return None, f"declared-not-independent:{request.experimental_unit}"


def _plan_input(request: SimplePowerRequest, effect: float, digest: str) -> PowerPlanInput:
    family = request.family
    assignment, exposure = _assignment(request, digest)
    fields: dict[str, Any] = {
        "query_id": f"simple-{digest[:16]}",
        "factor_id": "treatment",
        "contrast_id": f"contrast-{digest[:12]}",
        "endpoint_id": f"endpoint-{digest[:12]}",
        "endpoint_type": _outcome_type(request),
        "family": family,
        "tail": request.tail,
        "alpha": request.alpha,
        "target_power": request.power,
        "allocation_ratio": request.allocation_ratio,
        "factor_role": FactorRole.ASSIGNED_INTERVENTION,
        "contrast_type": ContrastType.ASSIGNED_INTERVENTION_EFFECT,
        "assignment_event_id": assignment,
        "exposure_cluster": exposure,
        "experimental_unit_type": request.experimental_unit,
        "sesoi": _sesoi(request, effect, digest),
        "dropout_rate": request.dropout,
        "multiplicity_m": request.multiplicity_m,
        "repeated_measures": family in _REPEATED_FAMILIES,
        "n_groups_k": request.n_groups_k if (request.n_groups_k or 0) > 1 else None,
        "n_predictors_p": request.n_predictors_p,
        "n_tested_q": request.n_tested_q,
        "chi2_df": request.chi2_df,
        "n_covariates": request.n_covariates,
        "n_measurements_m": request.n_measurements_m,
        "rm_correlation": request.rm_correlation,
        "nonsphericity_epsilon": request.nonsphericity_epsilon,
        "parent_distribution": request.parent_distribution,
        "p_discordant": request.p_discordant,
        "base_rate": request.base_rate,
        "exposure": request.exposure,
        "r2_other": request.r2_other,
        "event_probability": request.event_probability,
    }
    sign = _signed(request)
    if family in {
        PowerFamily.T_ONE_SAMPLE,
        PowerFamily.T_PAIRED,
        PowerFamily.T_TWO_SAMPLE,
        PowerFamily.WILCOXON_MANN_WHITNEY,
        PowerFamily.WILCOXON_SIGNED_RANK,
    }:
        fields["cohen_d"] = effect
    elif family in {
        PowerFamily.ANOVA_ONEWAY,
        PowerFamily.ANOVA_FACTORIAL,
        PowerFamily.ANCOVA,
        PowerFamily.RM_ANOVA_WITHIN,
        PowerFamily.RM_ANOVA_BETWEEN,
        PowerFamily.RM_ANOVA_INTERACTION,
    }:
        fields["cohen_f"] = effect
    elif family in {PowerFamily.REGRESSION_OMNIBUS, PowerFamily.REGRESSION_INCREASE}:
        fields["cohen_f2"] = effect
    elif family in {PowerFamily.CHI2_GOF, PowerFamily.CHI2_CONTINGENCY}:
        fields["cohen_w"] = effect
    elif family is PowerFamily.BINOMIAL_EXACT:
        assert request.p_baseline is not None
        fields["p0"] = request.p_baseline
        fields["p1"] = request.p_baseline + sign * effect
    elif family in {PowerFamily.Z_TWO_PROPORTIONS, PowerFamily.FISHER_OR_TWO_PROPORTIONS}:
        assert request.p_baseline is not None
        fields["p1"] = request.p_baseline
        fields["p2"] = request.p_baseline + sign * effect
    elif family is PowerFamily.MCNEMAR:
        fields["odds_ratio"] = effect
    elif family is PowerFamily.LOGISTIC_WALD:
        fields["odds_ratio"] = effect
        fields["p1"] = request.p_baseline
    elif family is PowerFamily.POISSON_RATE:
        fields["rate_ratio"] = effect
    elif family is PowerFamily.CORRELATION:
        fields["rho0"] = request.rho0
        fields["rho1"] = request.rho0 + sign * effect
    elif family is PowerFamily.LOGRANK:
        fields["hazard_ratio"] = effect
    return PowerPlanInput.model_validate(fields)


def _enrolled(n_total: int, dropout: float) -> int:
    return calc.apply_dropout(n_total, dropout)


def _fmt(value: float) -> str:
    return f"{value:.4g}"


def _pct(value: float) -> str:
    return f"{value * 100:.4g}%"


def _groups_clause(family: PowerFamily, per_group: tuple[int, ...]) -> tuple[str, str]:
    """Inciso " (n1, n2 per gruppo)" in IT/EN; vuoto se la famiglia non ha gruppi."""

    if not per_group or not uses_groups(family):
        return "", ""
    if len(per_group) <= 8:
        text = ", ".join(str(item) for item in per_group)
    else:
        text = f"{min(per_group)}-{max(per_group)} x {len(per_group)}"
    return f" ({text} per gruppo)", f" ({text} per group)"


# ---------------- Esecuzione ----------------


def run_simple(request: SimplePowerRequest) -> SimplePowerResult:
    """Esegue la richiesta semplice; i blocchi tornano come ``ok = False``."""

    digest = request_digest(request)
    base: dict[str, Any] = {
        "mode": request.mode,
        "family": request.family,
        "experimental_unit": request.experimental_unit,
        "request_digest": digest,
    }
    effect = _resolved_effect(request)
    missing = _missing_inputs(request, effect)
    if missing is not None:
        return SimplePowerResult(ok=False, blocked=missing, **base)
    if request.tail is Tail.ONE_SIDED and not is_directional(request.family):
        return SimplePowerResult(ok=False, blocked=_blocked("tail_not_supported"), **base)
    try:
        if request.mode is AnalysisMode.A_PRIORI:
            assert effect is not None
            return _run_a_priori(request, effect, digest, base)
        return _run_mode(request, effect, digest, base)
    except PowerBlockedError as exc:
        return SimplePowerResult(ok=False, blocked=_blocked(exc.code), **base)
    except PowerComputationError:
        return SimplePowerResult(ok=False, blocked=_blocked("computation_failed"), **base)
    except ValidationError:
        return SimplePowerResult(ok=False, blocked=_blocked("invalid_input"), **base)


def _run_a_priori(
    request: SimplePowerRequest, effect: float, digest: str, base: dict[str, Any]
) -> SimplePowerResult:
    payload = _plan_input(request, effect, digest)
    plan = build_power_plan(payload)
    warnings = _source_warnings(request, effect)
    required_events = None
    if request.family is PowerFamily.LOGRANK and payload.hazard_ratio is not None:
        events = fx.schoenfeld_events(
            payload.hazard_ratio,
            plan.alpha_effective,
            plan.target_power,
            request.tail is Tail.TWO_SIDED,
            request.allocation_ratio,
        )
        required_events = math.ceil(events - 1e-9)
    rows = tuple(
        SimpleSensitivityRow(
            effect=row.effect_value,
            power=row.achieved_power,
            n_total=row.required_total_eu,
            n_per_group=row.required_per_group,
            n_with_dropout=_enrolled(row.required_total_eu, request.dropout),
        )
        for row in plan.sensitivity
    )
    scale = effect_scale_for(request.family)
    unit = request.experimental_unit
    g_it, g_en = _groups_clause(request.family, plan.required_per_group)
    dropout = _pct(request.dropout)
    summary = BilingualText(
        it=(
            f"Servono {plan.required_total_eu} unità sperimentali indipendenti ({unit}) "
            f"analizzabili{g_it}; con dropout {dropout} arruolarne "
            f"{plan.required_total_with_dropout}. "
            f"Potenza {plan.achieved_power:.3f} (target {plan.target_power:g}) per "
            f"{scale} = {_fmt(effect)}, alpha {plan.alpha_effective:.4g}."
        ),
        en=(
            f"{plan.required_total_eu} independent experimental units ({unit}) must be "
            f"analysable{g_en}; with {dropout} dropout enrol "
            f"{plan.required_total_with_dropout}. "
            f"Power {plan.achieved_power:.3f} (target {plan.target_power:g}) for "
            f"{scale} = {_fmt(effect)}, alpha {plan.alpha_effective:.4g}."
        ),
    )
    return SimplePowerResult(
        ok=True,
        required_total_eu=plan.required_total_eu,
        required_per_group=plan.required_per_group,
        required_total_with_dropout=plan.required_total_with_dropout,
        achieved_power=plan.achieved_power,
        target_power=plan.target_power,
        effect=effect,
        effect_scale=scale,
        alternative_value=_alternative(request, effect),
        alpha=plan.alpha_nominal,
        alpha_effective=plan.alpha_effective,
        beta=1.0 - plan.achieved_power,
        method=plan.method.value,
        noncentrality=plan.noncentrality,
        critical_value=plan.critical_value,
        degrees_of_freedom=plan.degrees_of_freedom,
        actual_alpha=plan.actual_alpha,
        required_events=required_events,
        expected_events=(
            plan.required_total_eu * request.event_probability
            if request.event_probability is not None and request.family is PowerFamily.LOGRANK
            else None
        ),
        summary=summary,
        warnings=(*warnings, msg.HANDOFF_ONLY),
        assumptions=plan.assumptions,
        sensitivity_table=rows,
        plan=plan,
        **base,
    )


def _alternative(request: SimplePowerRequest, effect: float) -> float | None:
    if request.family in _PROPORTION_FAMILIES and request.p_baseline is not None:
        return request.p_baseline + _signed(request) * effect
    if request.family is PowerFamily.CORRELATION:
        return request.rho0 + _signed(request) * effect
    return None


def _run_mode(
    request: SimplePowerRequest, effect: float | None, digest: str, base: dict[str, Any]
) -> SimplePowerResult:
    assignment, exposure = _assignment(request, digest)
    preflight_gates(
        family=request.family,
        endpoint_type=_outcome_type(request),
        factor_role=FactorRole.ASSIGNED_INTERVENTION,
        contrast_type=ContrastType.ASSIGNED_INTERVENTION_EFFECT,
        assignment_event_id=assignment,
        exposure_cluster=exposure,
        sesoi=_sesoi(request, effect, digest) if effect is not None else None,
        repeated_measures=request.family in _REPEATED_FAMILIES,
        hierarchical_depth=1,
        cluster=None,
    )
    design = _design(request)
    sizes: dict[str, Any] = {"n_total": request.n_total, "n_per_group": request.n_per_group}
    warnings = _source_warnings(request, effect)
    if request.dropout > 0:
        warnings.append(msg.N_IS_ANALYSABLE)
    if request.mode is AnalysisMode.POST_HOC:
        assert effect is not None
        result = post_hoc(
            request.family,
            design,
            effect=effect,
            alpha=request.alpha,
            tail=request.tail,
            multiplicity_m=request.multiplicity_m,
            **sizes,
        )
        warnings.append(msg.POST_HOC_OBSERVED)
        rows = _post_hoc_rows(request, design, effect, sizes)
    elif request.mode is AnalysisMode.SENSITIVITY:
        assert request.power is not None
        result = sensitivity(
            request.family,
            design,
            alpha=request.alpha,
            target_power=request.power,
            tail=request.tail,
            multiplicity_m=request.multiplicity_m,
            **sizes,
        )
        if not result.attainable:
            return SimplePowerResult(
                ok=False,
                blocked=_blocked("not_attainable"),
                mode_result=result,
                **base,
            )
        rows = _sensitivity_rows(request, design, sizes)
        if effect is not None and result.effect_magnitude is not None:
            warnings.append(_compare_with_declared(request, effect, result))
    else:
        assert effect is not None and request.q_ratio is not None
        result = compromise(
            request.family,
            design,
            effect=effect,
            q_ratio=request.q_ratio,
            tail=request.tail,
            **sizes,
        )
        if not result.attainable:
            return SimplePowerResult(
                ok=False, blocked=_blocked("not_attainable"), mode_result=result, **base
            )
        rows = ()
    with_dropout = _enrolled(result.n_total, request.dropout)
    return SimplePowerResult(
        ok=True,
        required_total_eu=result.n_total,
        required_per_group=result.n_per_group,
        required_total_with_dropout=with_dropout,
        achieved_power=result.power,
        target_power=result.target_power,
        effect=result.effect,
        effect_scale=result.effect_scale,
        alternative_value=result.alternative_value,
        alpha=result.alpha_nominal,
        alpha_effective=result.alpha_effective,
        beta=result.beta,
        method=result.method,
        noncentrality=result.noncentrality,
        critical_value=result.critical_value,
        degrees_of_freedom=result.degrees_of_freedom,
        actual_alpha=result.actual_alpha,
        expected_events=result.expected_events,
        summary=_mode_summary(request, result, with_dropout),
        warnings=(*result.notes, *warnings, msg.HANDOFF_ONLY),
        sensitivity_table=rows,
        mode_result=result,
        **base,
    )


def _post_hoc_rows(
    request: SimplePowerRequest, design: PowerDesign, effect: float, sizes: dict[str, Any]
) -> tuple[SimpleSensitivityRow, ...]:
    rows: list[SimpleSensitivityRow] = []
    ratio = request.family in {
        PowerFamily.MCNEMAR,
        PowerFamily.LOGISTIC_WALD,
        PowerFamily.POISSON_RATE,
        PowerFamily.LOGRANK,
    }
    for multiplier in (0.75, 1.0, 1.25):
        scaled = effect**multiplier if ratio else effect * multiplier
        try:
            row = post_hoc(
                request.family,
                design,
                effect=scaled,
                alpha=request.alpha,
                tail=request.tail,
                multiplicity_m=request.multiplicity_m,
                **sizes,
            )
        except (PowerComputationError, PowerBlockedError):
            continue
        if row.power is None:
            continue
        rows.append(
            SimpleSensitivityRow(
                effect=scaled,
                power=row.power,
                n_total=row.n_total,
                n_per_group=row.n_per_group,
                n_with_dropout=_enrolled(row.n_total, request.dropout),
            )
        )
    return tuple(rows)


def _sensitivity_rows(
    request: SimplePowerRequest, design: PowerDesign, sizes: dict[str, Any]
) -> tuple[SimpleSensitivityRow, ...]:
    rows: list[SimpleSensitivityRow] = []
    powers = sorted({0.8, 0.9, 0.95, request.power or 0.8})
    for level in powers:
        try:
            row = sensitivity(
                request.family,
                design,
                alpha=request.alpha,
                target_power=level,
                tail=request.tail,
                multiplicity_m=request.multiplicity_m,
                **sizes,
            )
        except (PowerComputationError, PowerBlockedError):
            continue
        if not row.attainable or row.effect is None or row.power is None:
            continue
        rows.append(
            SimpleSensitivityRow(
                effect=row.effect,
                power=row.power,
                n_total=row.n_total,
                n_per_group=row.n_per_group,
                n_with_dropout=_enrolled(row.n_total, request.dropout),
            )
        )
    return tuple(rows)


def _compare_with_declared(
    request: SimplePowerRequest, effect: float, result: ModeResult
) -> BilingualText:
    declared = effect
    detectable = result.effect if result.effect is not None else 0.0
    is_ratio = request.family in {
        PowerFamily.MCNEMAR,
        PowerFamily.LOGISTIC_WALD,
        PowerFamily.POISSON_RATE,
        PowerFamily.LOGRANK,
    }
    declared_magnitude = abs(math.log(declared)) if is_ratio else declared
    covered = declared_magnitude >= (result.effect_magnitude or 0.0)
    if covered:
        return BilingualText(
            it=f"L'effetto dichiarato ({_fmt(declared)}) è almeno pari all'effetto minimo "
            f"rilevabile ({_fmt(detectable)}): il disegno ha la potenza richiesta per esso.",
            en=f"The declared effect ({_fmt(declared)}) is at least the minimum detectable "
            f"effect ({_fmt(detectable)}): the design has the requested power for it.",
        )
    return BilingualText(
        it=f"L'effetto dichiarato ({_fmt(declared)}) è più piccolo dell'effetto minimo "
        f"rilevabile ({_fmt(detectable)}): con questa numerosità il disegno è sottodimensionato "
        "per l'effetto di interesse.",
        en=f"The declared effect ({_fmt(declared)}) is smaller than the minimum detectable "
        f"effect ({_fmt(detectable)}): with this sample size the design is underpowered for "
        "the effect of interest.",
    )


def _mode_summary(
    request: SimplePowerRequest, result: ModeResult, with_dropout: int
) -> BilingualText:
    unit = request.experimental_unit
    g_it, g_en = _groups_clause(request.family, result.n_per_group)
    scale = result.effect_scale
    enrol_it = f"da arruolare con dropout {_pct(request.dropout)}: {with_dropout}"
    enrol_en = f"to enrol with {_pct(request.dropout)} dropout: {with_dropout}"
    if result.mode is AnalysisMode.SENSITIVITY:
        effect = _fmt(result.effect or 0.0)
        return BilingualText(
            it=f"Con {result.n_total} {unit} analizzabili{g_it}, alpha "
            f"{result.alpha_effective or result.alpha_nominal:.4g} e potenza "
            f"{result.target_power:g}, l'effetto minimo rilevabile è {scale} = {effect} "
            f"({enrol_it}).",
            en=f"With {result.n_total} analysable {unit}{g_en}, alpha "
            f"{result.alpha_effective or result.alpha_nominal:.4g} and power "
            f"{result.target_power:g}, the minimum detectable effect is {scale} = {effect} "
            f"({enrol_en}).",
        )
    if result.mode is AnalysisMode.POST_HOC:
        return BilingualText(
            it=f"Con {result.n_total} {unit} analizzabili{g_it} la potenza "
            f"per {scale} = {_fmt(result.effect or 0.0)} è {result.power or 0.0:.3f} "
            f"({enrol_it}).",
            en=f"With {result.n_total} analysable {unit}{g_en} the power for "
            f"{scale} = {_fmt(result.effect or 0.0)} is {result.power or 0.0:.3f} "
            f"({enrol_en}).",
        )
    return BilingualText(
        it=f"Compromesso con q = {result.q_ratio:g}: alpha = {result.alpha_nominal:.4g}, "
        f"beta = {result.beta or 0.0:.4g} (potenza {result.power or 0.0:.3f}) con "
        f"{result.n_total} {unit} ({enrol_it}).",
        en=f"Compromise with q = {result.q_ratio:g}: alpha = {result.alpha_nominal:.4g}, "
        f"beta = {result.beta or 0.0:.4g} (power {result.power or 0.0:.3f}) with "
        f"{result.n_total} {unit} ({enrol_en}).",
    )


# ---------------- Curve ----------------


class SimpleCurveRequest(SimplePowerRequest):
    """Richiesta di curva: i campi della richiesta semplice piu la griglia.

    ``mode`` e ignorato. Asse SAMPLE_SIZE: N da ``n_start`` a ``n_stop`` (per
    gruppo nelle famiglie con gruppi) con l'effetto dichiarato. Asse EFFECT:
    effetto da ``effect_start`` a ``effect_stop`` a N fissato
    (``n_total``/``n_per_group``). Alpha corretta per ``multiplicity_m``.
    """

    axis: CurveAxis = CurveAxis.SAMPLE_SIZE
    n_start: int | None = Field(default=None, ge=1, le=10_000_000)
    n_stop: int | None = Field(default=None, ge=1, le=10_000_000)
    effect_start: float | None = Field(default=None, gt=0, le=1000)
    effect_stop: float | None = Field(default=None, gt=0, le=1000)
    points: int = Field(default=25, ge=2, le=MAX_CURVE_POINTS)


class SimpleCurveResult(FrozenModel):
    """Esito della curva; candidato HANDOFF_ONLY."""

    ok: bool
    blocked: BlockedReason | None = None
    curve: PowerCurve | None = None
    warnings: tuple[BilingualText, ...] = ()
    request_digest: str = Field(min_length=12, max_length=64)
    strategy: str = Field(default="HANDOFF_ONLY")
    scientific_validation_status: str = Field(default="not_performed")


def _curve_missing(request: SimpleCurveRequest, effect: float | None) -> BlockedReason | None:
    missing = [
        name for name in _REQUIRED_DESIGN.get(request.family, ()) if getattr(request, name) is None
    ]
    if missing:
        return _blocked("missing_design", tuple(missing))
    if request.axis is CurveAxis.SAMPLE_SIZE:
        if effect is None:
            return _blocked("missing_effect", ("effect",))
        if _rationale_missing(request, effect):
            return _blocked("missing_rationale", ("effect_rationale",))
        if request.n_start is None or request.n_stop is None:
            return _blocked("missing_sample_size", ("n_start", "n_stop"))
        return None
    if request.n_total is None and request.n_per_group is None:
        return _blocked("missing_sample_size", ("n_total", "n_per_group"))
    if request.effect_start is None or request.effect_stop is None:
        return _blocked("missing_effect", ("effect_start", "effect_stop"))
    if _rationale_missing(request, effect):
        return _blocked("missing_rationale", ("effect_rationale",))
    return None


def run_curve(request: SimpleCurveRequest) -> SimpleCurveResult:
    """Curva di potenza dopo gli stessi gate della richiesta semplice."""

    digest = request_digest(request)
    effect = _resolved_effect(request)
    missing = _curve_missing(request, effect)
    if missing is not None:
        return SimpleCurveResult(ok=False, blocked=missing, request_digest=digest)
    if request.tail is Tail.ONE_SIDED and not is_directional(request.family):
        return SimpleCurveResult(
            ok=False, blocked=_blocked("tail_not_supported"), request_digest=digest
        )
    assignment, exposure = _assignment(request, digest)
    try:
        preflight_gates(
            family=request.family,
            endpoint_type=_outcome_type(request),
            factor_role=FactorRole.ASSIGNED_INTERVENTION,
            contrast_type=ContrastType.ASSIGNED_INTERVENTION_EFFECT,
            assignment_event_id=assignment,
            exposure_cluster=exposure,
            sesoi=_sesoi(request, effect, digest) if effect is not None else None,
            repeated_measures=request.family in _REPEATED_FAMILIES,
            hierarchical_depth=1,
            cluster=None,
        )
        alpha = calc.apply_bonferroni(request.alpha, request.multiplicity_m)
        design = _design(request)
        if request.axis is CurveAxis.SAMPLE_SIZE:
            assert effect is not None
            assert request.n_start is not None and request.n_stop is not None
            curve = power_curve_by_n(
                request.family,
                design,
                effect=effect,
                alpha=alpha,
                tail=request.tail,
                n_start=request.n_start,
                n_stop=request.n_stop,
                points=request.points,
                target_power=request.power,
            )
        else:
            assert request.effect_start is not None and request.effect_stop is not None
            curve = power_curve_by_effect(
                request.family,
                design,
                alpha=alpha,
                tail=request.tail,
                n_total=request.n_total,
                n_per_group=request.n_per_group,
                effect_start=request.effect_start,
                effect_stop=request.effect_stop,
                points=request.points,
                target_power=request.power,
            )
    except PowerBlockedError as exc:
        return SimpleCurveResult(ok=False, blocked=_blocked(exc.code), request_digest=digest)
    except PowerComputationError:
        return SimpleCurveResult(
            ok=False, blocked=_blocked("computation_failed"), request_digest=digest
        )
    except ValidationError:
        return SimpleCurveResult(ok=False, blocked=_blocked("invalid_input"), request_digest=digest)
    warnings = _source_warnings(request, effect)
    return SimpleCurveResult(
        ok=True,
        curve=curve,
        warnings=(*warnings, msg.HANDOFF_ONLY),
        request_digest=digest,
    )


def uses_per_group_sizes(family: PowerFamily) -> bool:
    """True se N si dichiara per gruppo (famiglie a due o k gruppi)."""

    return uses_groups(family)


__all__ = [
    "DEFAULT_OUTCOME",
    "FAMILY_ALIASES",
    "SOURCE_TO_SESOI",
    "BlockedReason",
    "EffectSource",
    "SimpleCurveRequest",
    "SimpleCurveResult",
    "SimplePowerRequest",
    "SimplePowerResult",
    "SimpleSensitivityRow",
    "request_digest",
    "run_curve",
    "run_simple",
    "uses_per_group_sizes",
]
