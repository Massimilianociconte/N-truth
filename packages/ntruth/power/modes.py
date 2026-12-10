"""Modalita di analisi stile G*Power: post hoc, sensitivity, compromesso.

- post hoc: potenza dati N ed effetto;
- sensitivity: effetto minimo rilevabile dati N, alpha e potenza (bisezione
  sull'effetto); e la domanda "ho 8 topi per gruppo, cosa posso rilevare?";
- compromesso: alpha e beta dati N, effetto e q = beta/alpha (G*Power).

La modalita a priori (N richiesto) resta nel planner (``build_power_plan``),
dove passano i gate EU/SESOI/applicabilita. Qui le funzioni sono calcoli puri
come in ``calculator``: i gate li applica il chiamante (``ntruth.power.simple``).
Ogni risultato e un candidato HANDOFF_ONLY, mai una raccomandazione di test.

Scala dell'effetto per famiglia (``effect``):
- t, rango: d (dz per paired e signed-rank); ANOVA/ANCOVA/RM: f; regressione: f2;
  chi2: w;
- proporzioni (due proporzioni, binomiale): differenza assoluta dalla
  proporzione di riferimento ``p_baseline``, verso ``direction``;
- correlazione: distanza |rho1 - rho0|, verso ``direction``;
- rapporti (McNemar e logistica: OR, Poisson: RR, log-rank: HR): il rapporto
  stesso; la grandezza interna e |ln(rapporto)|.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from pydantic import Field

from ntruth.power import calculator as calc
from ntruth.power import distributions as dist
from ntruth.power import families_extra as fx
from ntruth.power.calculator import MIN_SUPPORTED_ALPHA, PowerResult
from ntruth.power.errors import PowerBlockedError, PowerComputationError
from ntruth.power.messages import (
    COMPROMISE_IGNORES_MULTIPLICITY,
    CONVENTIONS,
    BilingualText,
)
from ntruth.power.schema import PowerFamily, Tail
from ntruth.schemas.core import FrozenModel


class AnalysisMode(StrEnum):
    """Tipo di analisi di potenza (terminologia G*Power)."""

    A_PRIORI = "A_PRIORI"
    POST_HOC = "POST_HOC"
    SENSITIVITY = "SENSITIVITY"
    COMPROMISE = "COMPROMISE"


class EffectDirection(StrEnum):
    """Verso dell'effetto rispetto al riferimento (proporzioni, rho, rapporti)."""

    INCREASE = "INCREASE"
    DECREASE = "DECREASE"


class PowerDesign(FrozenModel):
    """Parametri di disegno per famiglia; nessuno e inferito."""

    n_groups_k: int | None = Field(default=None, ge=1, le=1000)
    n_predictors_p: int | None = Field(default=None, ge=1, le=1000)
    n_tested_q: int | None = Field(default=None, ge=1, le=1000)
    chi2_df: int | None = Field(default=None, ge=1, le=10_000)
    n_covariates: int | None = Field(default=None, ge=0, le=1000)
    n_measurements_m: int | None = Field(default=None, ge=2, le=1000)
    rm_correlation: float | None = Field(default=None, gt=-1, lt=1)
    nonsphericity_epsilon: float | None = Field(default=None, gt=0, le=1)
    parent_distribution: fx.ParentDistribution | None = None
    p_baseline: float | None = Field(default=None, gt=0, lt=1)
    p_discordant: float | None = Field(default=None, gt=0, lt=1)
    base_rate: float | None = Field(default=None, gt=0, le=1e6)
    exposure: float | None = Field(default=None, gt=0, le=1e9)
    r2_other: float | None = Field(default=None, ge=0, lt=1)
    rho0: float = Field(default=0.0, ge=-fx.MAX_ABS_RHO, le=fx.MAX_ABS_RHO)
    correlation_method: fx.CorrelationMethod = fx.CorrelationMethod.EXACT
    event_probability: float | None = Field(default=None, gt=0, le=1)
    allocation_ratio: float = Field(default=1.0, ge=0.01, le=100)
    direction: EffectDirection | None = None


class ModeResult(FrozenModel):
    """Esito tipizzato di una modalita; candidato HANDOFF_ONLY."""

    mode: AnalysisMode
    family: PowerFamily
    effect_scale: str
    method: str
    tail: Tail
    attainable: bool = True
    alpha_nominal: float = Field(gt=0, lt=1)
    alpha_effective: float | None = Field(default=None, gt=0, lt=1)
    multiplicity_m: int = Field(default=1, ge=1)
    power: float | None = Field(default=None, ge=0, le=1)
    beta: float | None = Field(default=None, ge=0, le=1)
    target_power: float | None = Field(default=None, gt=0, lt=1)
    effect: float | None = None
    effect_magnitude: float | None = Field(default=None, ge=0)
    alternative_value: float | None = None
    q_ratio: float | None = Field(default=None, gt=0)
    n_per_group: tuple[int, ...] = ()
    n_total: int = Field(gt=0)
    noncentrality: float | None = None
    critical_value: float | None = None
    degrees_of_freedom: tuple[float, ...] = ()
    actual_alpha: float | None = None
    expected_events: float | None = None
    notes: tuple[BilingualText, ...] = ()
    strategy: str = Field(default="HANDOFF_ONLY")
    scientific_validation_status: str = Field(default="not_performed")


# ---------------- Registro delle famiglie ----------------


class _Layout(StrEnum):
    SINGLE = "SINGLE"  # un campione / coppie
    TWO_GROUP = "TWO_GROUP"  # due gruppi con allocazione
    K_GROUP = "K_GROUP"  # k gruppi bilanciati, N totale
    TOTAL = "TOTAL"  # N totale senza struttura di gruppi


class _Kind(StrEnum):
    MAGNITUDE = "MAGNITUDE"  # d, f, f2, w: grandezza = effetto
    DIFFERENCE = "DIFFERENCE"  # proporzioni e rho: distanza dal riferimento
    RATIO = "RATIO"  # OR, RR, HR: grandezza = |ln rapporto|


@dataclass(frozen=True, slots=True)
class _Sizes:
    per_group: tuple[int, ...]
    total: int


@dataclass(frozen=True, slots=True)
class _Outcome:
    result: PowerResult
    events: float | None = None


_PowerFn = Callable[[_Sizes, float, float, bool, PowerDesign], _Outcome]


@dataclass(frozen=True, slots=True)
class _Adapter:
    effect_scale: str
    method: str
    layout: _Layout
    kind: _Kind
    power: _PowerFn
    directional: bool = True  # False: test non direzionale (F, chi2, McNemar)
    max_magnitude: float = 10.0
    convention: str | None = None


def _two_sided(tail: Tail) -> bool:
    return tail is Tail.TWO_SIDED


def _need(value: float | int | None, name: str) -> float:
    if value is None:
        raise PowerBlockedError("missing_design", f"{name} richiesto per questa famiglia.")
    return float(value)


def _need_int(value: int | None, name: str) -> int:
    if value is None:
        raise PowerBlockedError("missing_design", f"{name} richiesto per questa famiglia.")
    return value


def _baseline(design: PowerDesign) -> float:
    if design.p_baseline is None:
        raise PowerBlockedError("missing_effect", "p_baseline richiesta per le proporzioni.")
    return design.p_baseline


def _direction(design: PowerDesign, default: EffectDirection) -> float:
    chosen = design.direction or default
    return 1.0 if chosen is EffectDirection.INCREASE else -1.0


def _alternative_proportion(design: PowerDesign, gap: float) -> float:
    base = _baseline(design)
    value = base + _direction(design, EffectDirection.INCREASE) * gap
    if not 0.0 < value < 1.0:
        raise PowerComputationError("proporzione alternativa fuori da (0, 1)")
    return value


def _alternative_rho(design: PowerDesign, gap: float) -> float:
    value = design.rho0 + _direction(design, EffectDirection.INCREASE) * gap
    if abs(value) > fx.MAX_ABS_RHO:
        raise PowerComputationError("rho1 fuori dal dominio supportato")
    return value


def _ratio(design: PowerDesign, magnitude: float, default: EffectDirection) -> float:
    return math.exp(_direction(design, default) * magnitude)


def _p_t1(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    return _Outcome(calc.power_t_one_sample(s.total, m, a, two))


def _p_t2(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    return _Outcome(calc.power_t_two_sample(s.per_group[0], s.per_group[1], m, a, two))


def _p_props(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    p1 = _baseline(d)
    p2 = _alternative_proportion(d, m)
    return _Outcome(calc.power_z_two_proportions(s.per_group[0], s.per_group[1], p1, p2, a, two))


def _p_anova(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    k = _need_int(d.n_groups_k, "n_groups_k")
    if k < 2:
        raise PowerBlockedError("missing_design", "ANOVA richiede almeno 2 gruppi.")
    return _Outcome(calc.power_anova(s.total, k, m, a))


def _p_factorial(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    cells = _need_int(d.n_groups_k, "n_groups_k (celle)")
    df1 = _need_int(d.n_tested_q, "n_tested_q (df numeratore)")
    return _Outcome(calc.power_anova_factorial(s.total, df1, cells, m, a))


def _p_reg(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    p = _need_int(d.n_predictors_p, "n_predictors_p")
    return _Outcome(calc.power_regression_omnibus(s.total, p, m, a))


def _p_reg_inc(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    p = _need_int(d.n_predictors_p, "n_predictors_p")
    q = _need_int(d.n_tested_q, "n_tested_q")
    return _Outcome(calc.power_regression_increase(s.total, p, q, m, a))


def _p_chi2(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    df = _need_int(d.chi2_df, "chi2_df")
    return _Outcome(calc.power_chi2(s.total, m, df, a))


def _p_binom(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    p0 = _baseline(d)
    p1 = _alternative_proportion(d, m)
    return _Outcome(calc.power_binomial_exact(s.total, p0, p1, a, two))


def _p_mcnemar(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    psi = _need(d.p_discordant, "p_discordant")
    return _Outcome(calc.power_mcnemar(s.total, psi, math.exp(m), a))


def _p_logistic(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    # Stessa approssimazione di calc.solve_n_logistic_hsieh (Hsieh et al. 1998).
    p1 = _baseline(d)
    r2 = d.r2_other or 0.0
    nc = m * math.sqrt(s.total * p1 * (1.0 - p1) * (1.0 - r2))
    crit = dist.norm_ppf(1.0 - a / 2.0) if two else dist.norm_ppf(1.0 - a)
    power = max(0.0, min(1.0, dist.norm_cdf(nc - crit)))
    return _Outcome(PowerResult(power=power, critical_value=crit, noncentrality=nc, df=()))


def _p_poisson(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    # Stessa approssimazione di calc.solve_n_poisson_rate (normale su log RR).
    base_rate = _need(d.base_rate, "base_rate")
    exposure = _need(d.exposure, "exposure")
    rr = _ratio(d, m, EffectDirection.INCREASE)
    n1, n2 = s.per_group
    mu0 = base_rate * exposure
    mu1 = base_rate * rr * exposure
    nc = m / math.sqrt(1.0 / (n1 * mu0) + 1.0 / (n2 * mu1))
    crit = dist.norm_ppf(1.0 - a / 2.0) if two else dist.norm_ppf(1.0 - a)
    power = max(0.0, min(1.0, dist.norm_cdf(nc - crit)))
    return _Outcome(PowerResult(power=power, critical_value=crit, noncentrality=nc, df=()))


def _p_corr(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    rho1 = _alternative_rho(d, m)
    return _Outcome(fx.power_correlation(s.total, rho1, a, two, d.rho0, d.correlation_method))


def _p_ancova(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    k = _need_int(d.n_groups_k, "n_groups_k")
    c = _need_int(d.n_covariates, "n_covariates")
    return _Outcome(fx.power_ancova(s.total, k, c, m, a, d.n_tested_q))


def _rm(effect: fx.RmEffect) -> _PowerFn:
    def power(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
        k = d.n_groups_k if d.n_groups_k is not None else 1
        if effect is not fx.RmEffect.WITHIN and d.n_groups_k is None:
            raise PowerBlockedError("missing_design", "n_groups_k richiesto.")
        return _Outcome(
            fx.power_rm_anova(
                effect,
                s.total,
                k,
                _need_int(d.n_measurements_m, "n_measurements_m"),
                _need(d.rm_correlation, "rm_correlation"),
                d.nonsphericity_epsilon if d.nonsphericity_epsilon is not None else 1.0,
                m,
                a,
            )
        )

    return power


def _are(d: PowerDesign) -> float:
    return fx.ARE_BY_PARENT[d.parent_distribution or fx.ParentDistribution.NORMAL]


def _p_wmw(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    return _Outcome(
        fx.power_wilcoxon_mann_whitney(s.per_group[0], s.per_group[1], m, a, two, _are(d))
    )


def _p_sr(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    return _Outcome(fx.power_wilcoxon_signed_rank(s.total, m, a, two, _are(d)))


def _p_logrank(s: _Sizes, m: float, a: float, two: bool, d: PowerDesign) -> _Outcome:
    event_probability = _need(d.event_probability, "event_probability")
    hr = _ratio(d, m, EffectDirection.DECREASE)
    result = fx.power_logrank(s.per_group[0], s.per_group[1], hr, event_probability, a, two)
    return _Outcome(result, events=s.total * event_probability)


_LN_RATIO_CAP = math.log(1000.0)

_ADAPTERS: dict[PowerFamily, _Adapter] = {
    PowerFamily.T_ONE_SAMPLE: _Adapter("d", "NONCENTRAL_T", _Layout.SINGLE, _Kind.MAGNITUDE, _p_t1),
    PowerFamily.T_PAIRED: _Adapter("dz", "NONCENTRAL_T", _Layout.SINGLE, _Kind.MAGNITUDE, _p_t1),
    PowerFamily.T_TWO_SAMPLE: _Adapter(
        "d", "NONCENTRAL_T", _Layout.TWO_GROUP, _Kind.MAGNITUDE, _p_t2
    ),
    PowerFamily.Z_TWO_PROPORTIONS: _Adapter(
        "p_diff",
        "NORMAL_APPROXIMATION",
        _Layout.TWO_GROUP,
        _Kind.DIFFERENCE,
        _p_props,
        convention="NORMAL_APPROXIMATION",
    ),
    PowerFamily.FISHER_OR_TWO_PROPORTIONS: _Adapter(
        "p_diff",
        "NORMAL_APPROXIMATION",
        _Layout.TWO_GROUP,
        _Kind.DIFFERENCE,
        _p_props,
        convention="NORMAL_APPROXIMATION",
    ),
    PowerFamily.ANOVA_ONEWAY: _Adapter(
        "f", "NONCENTRAL_F", _Layout.K_GROUP, _Kind.MAGNITUDE, _p_anova, directional=False
    ),
    PowerFamily.ANOVA_FACTORIAL: _Adapter(
        "f", "NONCENTRAL_F", _Layout.TOTAL, _Kind.MAGNITUDE, _p_factorial, directional=False
    ),
    PowerFamily.REGRESSION_OMNIBUS: _Adapter(
        "f2",
        "NONCENTRAL_F",
        _Layout.TOTAL,
        _Kind.MAGNITUDE,
        _p_reg,
        directional=False,
        max_magnitude=100.0,
    ),
    PowerFamily.REGRESSION_INCREASE: _Adapter(
        "f2",
        "NONCENTRAL_F",
        _Layout.TOTAL,
        _Kind.MAGNITUDE,
        _p_reg_inc,
        directional=False,
        max_magnitude=100.0,
    ),
    PowerFamily.CHI2_GOF: _Adapter(
        "w", "NONCENTRAL_CHI2", _Layout.TOTAL, _Kind.MAGNITUDE, _p_chi2, directional=False
    ),
    PowerFamily.CHI2_CONTINGENCY: _Adapter(
        "w", "NONCENTRAL_CHI2", _Layout.TOTAL, _Kind.MAGNITUDE, _p_chi2, directional=False
    ),
    PowerFamily.BINOMIAL_EXACT: _Adapter(
        "g",
        "EXACT_ENUMERATION",
        _Layout.TOTAL,
        _Kind.DIFFERENCE,
        _p_binom,
        convention="EXACT_BINOMIAL",
    ),
    PowerFamily.MCNEMAR: _Adapter(
        "or",
        "NORMAL_APPROXIMATION",
        _Layout.TOTAL,
        _Kind.RATIO,
        _p_mcnemar,
        directional=False,
        max_magnitude=_LN_RATIO_CAP,
        convention="NORMAL_APPROXIMATION",
    ),
    PowerFamily.LOGISTIC_WALD: _Adapter(
        "or",
        "NORMAL_APPROXIMATION",
        _Layout.TOTAL,
        _Kind.RATIO,
        _p_logistic,
        max_magnitude=_LN_RATIO_CAP,
        convention="NORMAL_APPROXIMATION",
    ),
    PowerFamily.POISSON_RATE: _Adapter(
        "rr",
        "NORMAL_APPROXIMATION",
        _Layout.TWO_GROUP,
        _Kind.RATIO,
        _p_poisson,
        max_magnitude=_LN_RATIO_CAP,
        convention="NORMAL_APPROXIMATION",
    ),
    PowerFamily.CORRELATION: _Adapter(
        "r", "EXACT_R_DISTRIBUTION", _Layout.TOTAL, _Kind.DIFFERENCE, _p_corr
    ),
    PowerFamily.ANCOVA: _Adapter(
        "f",
        "NONCENTRAL_F",
        _Layout.K_GROUP,
        _Kind.MAGNITUDE,
        _p_ancova,
        directional=False,
        convention="ANCOVA",
    ),
    PowerFamily.RM_ANOVA_WITHIN: _Adapter(
        "f",
        "NONCENTRAL_F",
        _Layout.K_GROUP,
        _Kind.MAGNITUDE,
        _rm(fx.RmEffect.WITHIN),
        directional=False,
        convention="RM_ANOVA",
    ),
    PowerFamily.RM_ANOVA_BETWEEN: _Adapter(
        "f",
        "NONCENTRAL_F",
        _Layout.K_GROUP,
        _Kind.MAGNITUDE,
        _rm(fx.RmEffect.BETWEEN),
        directional=False,
        convention="RM_ANOVA",
    ),
    PowerFamily.RM_ANOVA_INTERACTION: _Adapter(
        "f",
        "NONCENTRAL_F",
        _Layout.K_GROUP,
        _Kind.MAGNITUDE,
        _rm(fx.RmEffect.INTERACTION),
        directional=False,
        convention="RM_ANOVA",
    ),
    PowerFamily.WILCOXON_MANN_WHITNEY: _Adapter(
        "d", "ARE_NONCENTRAL_T", _Layout.TWO_GROUP, _Kind.MAGNITUDE, _p_wmw, convention="RANK_ARE"
    ),
    PowerFamily.WILCOXON_SIGNED_RANK: _Adapter(
        "dz", "ARE_NONCENTRAL_T", _Layout.SINGLE, _Kind.MAGNITUDE, _p_sr, convention="RANK_ARE"
    ),
    PowerFamily.LOGRANK: _Adapter(
        "hr",
        "SCHOENFELD_EVENTS",
        _Layout.TWO_GROUP,
        _Kind.RATIO,
        _p_logrank,
        max_magnitude=math.log(100.0),
        convention="LOGRANK",
    ),
}

#: Verso di default per i rapporti quando non e dichiarato.
_DEFAULT_DIRECTION: dict[PowerFamily, EffectDirection] = {
    PowerFamily.LOGRANK: EffectDirection.DECREASE,
}


def supported_families() -> tuple[PowerFamily, ...]:
    """Famiglie coperte dalle modalita (tutte quelle del planner)."""

    return tuple(_ADAPTERS)


def _adapter(family: PowerFamily) -> _Adapter:
    try:
        return _ADAPTERS[family]
    except KeyError as exc:
        raise PowerBlockedError("unknown_family", f"Famiglia non gestita: {family}") from exc


def is_directional(family: PowerFamily) -> bool:
    """False per i test non direzionali (F, chi2, McNemar): solo bilaterale."""

    return _adapter(family).directional


def effect_scale(family: PowerFamily) -> str:
    """Scala dell'effetto attesa dalle modalita per la famiglia."""

    return _adapter(family).effect_scale


def uses_groups(family: PowerFamily) -> bool:
    """True se la numerosita e per gruppo (due gruppi o k gruppi)."""

    return _adapter(family).layout in {_Layout.TWO_GROUP, _Layout.K_GROUP}


def _method_name(family: PowerFamily, design: PowerDesign) -> str:
    if family is PowerFamily.CORRELATION:
        return design.correlation_method.value
    return _adapter(family).method


def _convention_notes(family: PowerFamily, design: PowerDesign) -> tuple[BilingualText, ...]:
    if family is PowerFamily.CORRELATION:
        key = (
            "CORRELATION_FISHER_Z"
            if design.correlation_method is fx.CorrelationMethod.FISHER_Z
            else "CORRELATION_EXACT"
        )
        return (CONVENTIONS[key],)
    convention = _adapter(family).convention
    return (CONVENTIONS[convention],) if convention is not None else ()


# ---------------- Numerosita ----------------


def _group_count(family: PowerFamily, design: PowerDesign) -> int:
    if family is PowerFamily.RM_ANOVA_WITHIN and design.n_groups_k is None:
        return 1
    return _need_int(design.n_groups_k, "n_groups_k")


def resolve_sizes(
    family: PowerFamily,
    design: PowerDesign,
    *,
    n_total: int | None = None,
    n_per_group: tuple[int, ...] | None = None,
) -> tuple[tuple[int, ...], int]:
    """(numerosita per gruppo, totale) dalla forma dichiarata dall'utente.

    Due gruppi: ``n_per_group`` = (n1, n2), oppure (n,) con n2 = ceil(ratio * n),
    oppure ``n_total`` diviso secondo l'allocazione. k gruppi: (n,) per gruppo
    (totale n * k), k valori, oppure ``n_total``. Altrimenti: N totale.
    """

    sizes = _resolve(family, design, n_total, n_per_group)
    return sizes.per_group, sizes.total


def _resolve(
    family: PowerFamily,
    design: PowerDesign,
    n_total: int | None,
    n_per_group: tuple[int, ...] | None,
) -> _Sizes:
    layout = _adapter(family).layout
    if n_per_group is not None and (
        not n_per_group or any(item < 1 for item in n_per_group) or len(n_per_group) > 1000
    ):
        raise PowerBlockedError("missing_sample_size", "n_per_group non valido.")
    if n_total is not None and n_total < 1:
        raise PowerBlockedError("missing_sample_size", "n_total deve essere >= 1.")
    if n_total is None and n_per_group is None:
        raise PowerBlockedError("missing_sample_size", "Numerosità richiesta.")
    if layout is _Layout.TWO_GROUP:
        ratio = design.allocation_ratio
        if n_per_group is not None:
            if len(n_per_group) == 2:
                n1, n2 = n_per_group
            elif len(n_per_group) == 1:
                n1 = n_per_group[0]
                n2 = max(1, math.ceil(ratio * n1 - 1e-9))
            else:
                raise PowerBlockedError(
                    "missing_sample_size", "Due gruppi: indicare n per gruppo o (n1, n2)."
                )
        else:
            assert n_total is not None
            n1 = max(1, round(n_total / (1.0 + ratio)))
            n2 = n_total - n1
            if n2 < 1:
                raise PowerBlockedError("missing_sample_size", "N totale troppo piccolo.")
        return _Sizes(per_group=(n1, n2), total=n1 + n2)
    if layout is _Layout.K_GROUP:
        k = _group_count(family, design)
        if n_per_group is not None:
            if len(n_per_group) == 1:
                return _Sizes(per_group=tuple([n_per_group[0]] * k), total=n_per_group[0] * k)
            if len(n_per_group) != k:
                raise PowerBlockedError(
                    "missing_sample_size", f"Servono {k} numerosità per gruppo o una sola."
                )
            return _Sizes(per_group=tuple(n_per_group), total=sum(n_per_group))
        assert n_total is not None
        base, extra = divmod(n_total, k)
        per_group = tuple(base + (1 if index < extra else 0) for index in range(k))
        return _Sizes(per_group=per_group, total=n_total)
    if n_per_group is not None:
        if len(n_per_group) != 1:
            raise PowerBlockedError("missing_sample_size", "Indicare un solo N totale.")
        total = n_per_group[0]
    else:
        assert n_total is not None
        total = n_total
    return _Sizes(per_group=(total,), total=total)


# ---------------- Grandezza interna dell'effetto ----------------


def effect_to_magnitude(family: PowerFamily, effect: float) -> float:
    """Grandezza interna (> 0) dall'effetto sulla scala della famiglia."""

    adapter = _adapter(family)
    if adapter.kind is _Kind.RATIO:
        if effect <= 0:
            raise PowerComputationError("il rapporto deve essere > 0")
        magnitude = abs(math.log(effect))
        if magnitude == 0.0:
            raise PowerBlockedError("null_effect", "Rapporto = 1: nessun effetto.")
        return magnitude
    if effect <= 0:
        raise PowerBlockedError("null_effect", "L'effetto deve essere > 0.")
    return effect


def _design_for_effect(family: PowerFamily, design: PowerDesign, effect: float) -> PowerDesign:
    """Per i rapporti il verso viene dal valore stesso (OR < 1 = DECREASE)."""

    if _adapter(family).kind is _Kind.RATIO and effect > 0 and effect != 1.0:
        direction = EffectDirection.INCREASE if effect > 1.0 else EffectDirection.DECREASE
        return design.model_copy(update={"direction": direction})
    return design


def magnitude_to_effect(family: PowerFamily, design: PowerDesign, magnitude: float) -> float:
    """Effetto sulla scala della famiglia dalla grandezza interna."""

    adapter = _adapter(family)
    if adapter.kind is _Kind.RATIO:
        return _ratio(design, magnitude, _DEFAULT_DIRECTION.get(family, EffectDirection.INCREASE))
    return magnitude


def _alternative_value(family: PowerFamily, design: PowerDesign, magnitude: float) -> float | None:
    if family in {
        PowerFamily.Z_TWO_PROPORTIONS,
        PowerFamily.FISHER_OR_TWO_PROPORTIONS,
        PowerFamily.BINOMIAL_EXACT,
    }:
        return _alternative_proportion(design, magnitude)
    if family is PowerFamily.CORRELATION:
        return _alternative_rho(design, magnitude)
    return None


def _magnitude_cap(family: PowerFamily, design: PowerDesign) -> float:
    adapter = _adapter(family)
    if family is PowerFamily.CORRELATION:
        sign = _direction(design, EffectDirection.INCREASE)
        return fx.MAX_ABS_RHO - sign * design.rho0
    if adapter.kind is _Kind.DIFFERENCE:
        base = _baseline(design)
        sign = _direction(design, EffectDirection.INCREASE)
        return (1.0 - base if sign > 0 else base) - 1e-6
    return adapter.max_magnitude


# ---------------- Calcolo della potenza ----------------


def _check_tail(family: PowerFamily, tail: Tail) -> None:
    if tail is Tail.ONE_SIDED and not _adapter(family).directional:
        raise PowerBlockedError(
            "tail_not_supported",
            f"{family.value}: test non direzionale, solo bilaterale.",
        )


def _check_alpha(alpha: float) -> None:
    if not 0.0 < alpha < 1.0:
        raise PowerComputationError(f"alpha deve stare in (0, 1); ricevuto {alpha!r}")
    if alpha < MIN_SUPPORTED_ALPHA:
        raise PowerComputationError(
            f"alpha {alpha!r} sotto il minimo supportato {MIN_SUPPORTED_ALPHA:g}"
        )


def _evaluate(
    family: PowerFamily,
    design: PowerDesign,
    sizes: _Sizes,
    magnitude: float,
    alpha: float,
    tail: Tail,
) -> _Outcome:
    return _adapter(family).power(sizes, magnitude, alpha, _two_sided(tail), design)


def power_at(
    family: PowerFamily,
    design: PowerDesign,
    *,
    effect: float,
    alpha: float,
    tail: Tail,
    n_total: int | None = None,
    n_per_group: tuple[int, ...] | None = None,
) -> PowerResult:
    """Potenza per una famiglia, un effetto e una numerosita (uso interno e curve)."""

    _check_tail(family, tail)
    _check_alpha(alpha)
    sizes = _resolve(family, design, n_total, n_per_group)
    design = _design_for_effect(family, design, effect)
    magnitude = effect_to_magnitude(family, effect)
    return _evaluate(family, design, sizes, magnitude, alpha, tail).result


def post_hoc(
    family: PowerFamily,
    design: PowerDesign,
    *,
    effect: float,
    alpha: float,
    tail: Tail = Tail.TWO_SIDED,
    n_total: int | None = None,
    n_per_group: tuple[int, ...] | None = None,
    multiplicity_m: int = 1,
) -> ModeResult:
    """Potenza dati N ed effetto (alpha corretta Bonferroni su m)."""

    _check_tail(family, tail)
    if multiplicity_m < 1:
        raise PowerComputationError("multiplicity_m deve essere >= 1")
    alpha_eff = alpha / multiplicity_m
    _check_alpha(alpha_eff)
    sizes = _resolve(family, design, n_total, n_per_group)
    design = _design_for_effect(family, design, effect)
    magnitude = effect_to_magnitude(family, effect)
    outcome = _evaluate(family, design, sizes, magnitude, alpha_eff, tail)
    result = outcome.result
    return ModeResult(
        mode=AnalysisMode.POST_HOC,
        family=family,
        effect_scale=effect_scale(family),
        method=_method_name(family, design),
        tail=tail,
        alpha_nominal=alpha,
        alpha_effective=alpha_eff,
        multiplicity_m=multiplicity_m,
        power=result.power,
        beta=1.0 - result.power,
        effect=effect,
        effect_magnitude=magnitude,
        alternative_value=_alternative_value(family, design, magnitude),
        n_per_group=sizes.per_group,
        n_total=sizes.total,
        noncentrality=result.noncentrality,
        critical_value=result.critical_value,
        degrees_of_freedom=result.df,
        actual_alpha=result.actual_alpha,
        expected_events=outcome.events,
        notes=_convention_notes(family, design),
    )


#: Iterazioni massime della bisezione (sensitivity e compromesso).
_BISECTION_STEPS = 200


def sensitivity(
    family: PowerFamily,
    design: PowerDesign,
    *,
    alpha: float,
    target_power: float,
    tail: Tail = Tail.TWO_SIDED,
    n_total: int | None = None,
    n_per_group: tuple[int, ...] | None = None,
    multiplicity_m: int = 1,
) -> ModeResult:
    """Effetto minimo rilevabile dati N, alpha e potenza (bisezione sull'effetto).

    Restituisce il piu piccolo effetto (entro tolleranza relativa 1e-9) con
    potenza >= target. Se nemmeno l'effetto massimo del dominio raggiunge la
    potenza, ``attainable`` e False e ``effect`` e None.
    """

    _check_tail(family, tail)
    if not 0.0 < target_power < 1.0:
        raise PowerComputationError("target_power deve stare in (0, 1)")
    if multiplicity_m < 1:
        raise PowerComputationError("multiplicity_m deve essere >= 1")
    alpha_eff = alpha / multiplicity_m
    _check_alpha(alpha_eff)
    if target_power <= alpha_eff:
        raise PowerComputationError("target_power deve superare alpha")
    sizes = _resolve(family, design, n_total, n_per_group)
    if design.direction is None and family in _DEFAULT_DIRECTION:
        design = design.model_copy(update={"direction": _DEFAULT_DIRECTION[family]})
    cap = _magnitude_cap(family, design)
    if cap <= 0:
        raise PowerBlockedError("not_attainable", "Nessun effetto possibile nel dominio.")

    def power_of(magnitude: float) -> _Outcome:
        return _evaluate(family, design, sizes, magnitude, alpha_eff, tail)

    low = 0.0
    high = min(cap, 0.05 * cap if cap > 1.0 else 0.25 * cap)
    outcome = power_of(high)
    while outcome.result.power < target_power:
        low = high
        if high >= cap:
            return ModeResult(
                mode=AnalysisMode.SENSITIVITY,
                family=family,
                effect_scale=effect_scale(family),
                method=_method_name(family, design),
                tail=tail,
                attainable=False,
                alpha_nominal=alpha,
                alpha_effective=alpha_eff,
                multiplicity_m=multiplicity_m,
                power=outcome.result.power,
                target_power=target_power,
                n_per_group=sizes.per_group,
                n_total=sizes.total,
                notes=(
                    *_convention_notes(family, design),
                    BilingualText(
                        it="Potenza non raggiungibile nemmeno con l'effetto massimo del "
                        "dominio: con questa numerosità nessun effetto plausibile è "
                        "rilevabile alla potenza richiesta.",
                        en="Power cannot be reached even with the largest effect in the "
                        "range: with this sample size no plausible effect is detectable at "
                        "the requested power.",
                    ),
                ),
            )
        high = min(cap, high * 2.0)
        outcome = power_of(high)
    for _ in range(_BISECTION_STEPS):
        if high - low <= max(1e-12, 1e-9 * high):
            break
        mid = 0.5 * (low + high)
        candidate = power_of(mid)
        if candidate.result.power >= target_power:
            high, outcome = mid, candidate
        else:
            low = mid
    result = outcome.result
    return ModeResult(
        mode=AnalysisMode.SENSITIVITY,
        family=family,
        effect_scale=effect_scale(family),
        method=_method_name(family, design),
        tail=tail,
        alpha_nominal=alpha,
        alpha_effective=alpha_eff,
        multiplicity_m=multiplicity_m,
        power=result.power,
        beta=1.0 - result.power,
        target_power=target_power,
        effect=magnitude_to_effect(family, design, high),
        effect_magnitude=high,
        alternative_value=_alternative_value(family, design, high),
        n_per_group=sizes.per_group,
        n_total=sizes.total,
        noncentrality=result.noncentrality,
        critical_value=result.critical_value,
        degrees_of_freedom=result.df,
        actual_alpha=result.actual_alpha,
        expected_events=outcome.events,
        notes=_convention_notes(family, design),
    )


def compromise(
    family: PowerFamily,
    design: PowerDesign,
    *,
    effect: float,
    q_ratio: float,
    tail: Tail = Tail.TWO_SIDED,
    n_total: int | None = None,
    n_per_group: tuple[int, ...] | None = None,
) -> ModeResult:
    """Alpha e beta con beta = q * alpha dati N ed effetto (G*Power "compromise").

    beta(alpha) - q * alpha e decrescente in alpha: radice per bisezione su
    log(alpha) in [MIN_SUPPORTED_ALPHA, 1). Se la radice cade sotto il minimo
    supportato il risultato e ``attainable = False``.
    """

    _check_tail(family, tail)
    if family is PowerFamily.BINOMIAL_EXACT:
        raise PowerBlockedError(
            "compromise_not_supported",
            "Compromesso non significativo per il binomiale esatto (regione critica discreta).",
        )
    if not 0.0 < q_ratio <= 1e6:
        raise PowerComputationError("q_ratio deve stare in (0, 1e6]")
    sizes = _resolve(family, design, n_total, n_per_group)
    design = _design_for_effect(family, design, effect)
    magnitude = effect_to_magnitude(family, effect)

    def gap(alpha: float) -> tuple[float, _Outcome]:
        outcome = _evaluate(family, design, sizes, magnitude, alpha, tail)
        return (1.0 - outcome.result.power) - q_ratio * alpha, outcome

    low = MIN_SUPPORTED_ALPHA
    high = 1.0 - 1e-9
    low_gap, low_outcome = gap(low)
    high_gap, high_outcome = gap(high)
    notes = (*_convention_notes(family, design), COMPROMISE_IGNORES_MULTIPLICITY)
    if low_gap <= 0.0 or high_gap > 0.0:
        edge_alpha, edge = (low, low_outcome) if low_gap <= 0.0 else (high, high_outcome)
        reason = (
            BilingualText(
                it="Il compromesso richiederebbe alpha sotto il minimo supportato "
                f"({MIN_SUPPORTED_ALPHA:g}): la potenza è già prossima a 1.",
                en="The compromise would need alpha below the supported minimum "
                f"({MIN_SUPPORTED_ALPHA:g}): power is already close to 1.",
            )
            if low_gap <= 0.0
            else BilingualText(
                it="Nessun alpha in (0, 1) soddisfa beta = q * alpha con questo q: "
                "aumentare q o la numerosità.",
                en="No alpha in (0, 1) satisfies beta = q * alpha with this q: increase q "
                "or the sample size.",
            )
        )
        return ModeResult(
            mode=AnalysisMode.COMPROMISE,
            family=family,
            effect_scale=effect_scale(family),
            method=_method_name(family, design),
            tail=tail,
            attainable=False,
            alpha_nominal=edge_alpha,
            power=edge.result.power,
            beta=1.0 - edge.result.power,
            effect=effect,
            effect_magnitude=magnitude,
            q_ratio=q_ratio,
            n_per_group=sizes.per_group,
            n_total=sizes.total,
            notes=(*notes, reason),
        )
    log_low, log_high = math.log(low), math.log(high)
    outcome = low_outcome
    for _ in range(_BISECTION_STEPS):
        if log_high - log_low <= 1e-12:
            break
        mid = 0.5 * (log_low + log_high)
        value, candidate = gap(math.exp(mid))
        if value > 0.0:
            log_low = mid
        else:
            log_high = mid
            outcome = candidate
    alpha = math.exp(log_high)
    _, outcome = gap(alpha)
    result = outcome.result
    return ModeResult(
        mode=AnalysisMode.COMPROMISE,
        family=family,
        effect_scale=effect_scale(family),
        method=_method_name(family, design),
        tail=tail,
        alpha_nominal=alpha,
        alpha_effective=alpha,
        power=result.power,
        beta=1.0 - result.power,
        effect=effect,
        effect_magnitude=magnitude,
        alternative_value=_alternative_value(family, design, magnitude),
        q_ratio=q_ratio,
        n_per_group=sizes.per_group,
        n_total=sizes.total,
        noncentrality=result.noncentrality,
        critical_value=result.critical_value,
        degrees_of_freedom=result.df,
        actual_alpha=result.actual_alpha,
        expected_events=outcome.events,
        notes=notes,
    )


__all__ = [
    "AnalysisMode",
    "EffectDirection",
    "ModeResult",
    "PowerDesign",
    "compromise",
    "effect_scale",
    "effect_to_magnitude",
    "is_directional",
    "magnitude_to_effect",
    "post_hoc",
    "power_at",
    "resolve_sizes",
    "sensitivity",
    "supported_families",
    "uses_groups",
]
