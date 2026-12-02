"""Famiglie aggiuntive stile G*Power 3.1: correlazione, ANCOVA, misure ripetute,
test di rango (metodo A.R.E.) e log-rank (eventi di Schoenfeld).

Ogni famiglia ha una funzione ``power_*`` (potenza per N dato) e un solver
``solve_n_*`` (minimo N intero con potenza >= target, arrotondato verso l'alto
come in G*Power). Tutto in sola stdlib, deterministico, senza RNG.

Convenzioni dichiarate (le stesse finiscono nell'output tramite ``*_CONVENTION``):

- Correlazione, modello normale bivariato. Metodo esatto: la distribuzione di
  r e una mistura con pesi binomiali negativi di beta incomplete, ottenuta
  integrando in forma chiusa la rappresentazione condizionale
  ``sqrt(n-2) r / sqrt(1-r^2) | W ~ t'_{n-2}(rho sqrt(W) / sqrt(1-rho^2))``,
  ``W ~ chi2_{n-1}`` (t della pendenza dato X) sulla serie di Lenth/Guenther
  della t noncentrale. Con H0 rho = rho0 != 0 i valori critici sono a code
  uguali (alpha/2 per coda nel bilaterale). In alternativa, approssimazione z
  di Fisher senza correzione di bias, dichiarata come tale.
- ANCOVA a effetti fissi: lambda = f^2 N, df1 = k - 1 (o il df del contrasto
  dichiarato), df2 = N - k - covariate.
- ANOVA a misure ripetute, convenzione di default di G*Power 3.1 (opzione
  "as in GPower 3.0", Faul et al. 2007): f e definito sulla deviazione standard
  delle singole misure; con m misure a simmetria composta di correlazione rho e
  correzione di non sfericita epsilon
  between:      lambda = f^2 N m / (1 + (m-1) rho),   df = (k-1, N-k)
  within:       lambda = f^2 N m eps / (1 - rho),     df = ((m-1) eps, (N-k)(m-1) eps)
  interazione:  lambda = f^2 N m eps / (1 - rho),     df = ((k-1)(m-1) eps, (N-k)(m-1) eps)
  Altri software (opzioni "as in SPSS" o "as in Cohen 1988") definiscono f
  diversamente: lo stesso numero di f da N diversi.
- Wilcoxon-Mann-Whitney e Wilcoxon signed-rank, metodo A.R.E.: il test di
  rango con N unita ha la potenza del t test con ARE * N unita; potenza dalla
  t noncentrale con delta = d sqrt(ARE n1 n2 / (n1 + n2)) e df = ARE (n1 + n2) - 2
  (signed-rank: delta = dz sqrt(ARE n), df = ARE n - 1). ARE della distribuzione
  madre: normale 3/pi, logistica pi^2/9, Laplace 3/2, minimo 0.864 (108/125).
  E un'approssimazione asintotica: con N piccoli la potenza reale differisce.
- Log-rank, formula di Schoenfeld: eventi richiesti
  D = (z_{1-a} + z_{1-b})^2 / (p1 p2 ln(HR)^2) con p1, p2 le quote di
  allocazione; N totale = D / probabilita di evento complessiva dichiarata.
  Potenza = Phi(|ln HR| sqrt(D p1 p2) - z_crit), senza il termine della coda
  opposta (< alpha/2), come nella formula degli eventi.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from ntruth.power import distributions as dist
from ntruth.power.calculator import (
    PowerResult,
    SolveResult,
    _check_alpha_power,
    solve_minimum_n,
)
from ntruth.power.errors import PowerComputationError

# ---------------- Correlazione: distribuzione esatta di r ----------------


class CorrelationMethod(StrEnum):
    """Metodo di calcolo per la correlazione nel modello normale bivariato."""

    EXACT = "EXACT_R_DISTRIBUTION"
    FISHER_Z = "FISHER_Z_APPROXIMATION"


CORRELATION_CONVENTION = (
    "Modello normale bivariato; metodo esatto sulla distribuzione di r (mistura a pesi "
    "binomiali negativi di beta incomplete) oppure z di Fisher senza correzione di bias. "
    "Con rho0 != 0 valori critici a code uguali."
)

#: Peso sotto il quale un termine della mistura e trascurabile.
_MIX_FLOOR = 1e-17
#: Termini massimi della mistura: oltre, fail-closed invece di minuti di calcolo.
_MIX_MAX_TERMS = 200_000
#: |rho| massimo supportato dal metodo esatto (oltre, i termini esplodono).
MAX_ABS_RHO = 0.999

_R_PPF_CACHE: dict[tuple[float, float, int], float] = {}
_R_PPF_CACHE_MAX = 512


def _mixture_from_mode(
    start: int,
    start_log_weight: float,
    up_ratio: Callable[[int], float],
    term: Callable[[int], float],
) -> float:
    """Somma ``sum_j w_j term(j)`` partendo da ``start`` verso entrambe le code.

    ``up_ratio(j)`` vale ``w_{j+1} / w_j``. I pesi sono propagati per rapporti a
    partire dal valore in spazio logaritmico: nessun underflow di ``w_0``.
    """

    weight0 = math.exp(start_log_weight)
    total = weight0 * term(start)
    weight = weight0
    j = start
    count = 0
    while True:
        weight *= up_ratio(j)
        j += 1
        count += 1
        if weight <= _MIX_FLOOR and j > start + 1:
            break
        total += weight * term(j)
        if count > _MIX_MAX_TERMS:
            raise PowerComputationError("distribuzione di r: serie non convergente nel dominio")
    weight = weight0
    j = start
    while j > 0:
        weight /= up_ratio(j - 1)
        j -= 1
        if weight <= _MIX_FLOOR:
            break
        total += weight * term(j)
    return total


def _check_rho(rho: float, name: str = "rho") -> None:
    if not -MAX_ABS_RHO <= rho <= MAX_ABS_RHO:
        raise PowerComputationError(f"{name} deve stare in [-{MAX_ABS_RHO}, {MAX_ABS_RHO}]")


def _r_cdf_nonnegative(c: float, rho: float, n: int) -> float:
    """P(r <= c) per c >= 0 (serie a pesi binomiali negativi)."""

    k = n - 1
    half_k = k / 2.0
    b = (n - 2) / 2.0
    one_minus = 1.0 - rho * rho
    base = dist.t_cdf(float(k), -rho * math.sqrt(k) / math.sqrt(one_minus))
    if c == 0.0:
        return base
    x = c * c
    if x >= 1.0:
        return 1.0
    if rho == 0.0:
        return max(0.0, min(1.0, base + 0.5 * dist.beta_inc(0.5, b, x)))
    rho2 = rho * rho
    log_rho2 = math.log(rho2)
    log_scale = half_k * math.log(one_minus)
    # Moda approssimata della binomiale negativa NB(k/2, rho^2).
    start = max(0, int(half_k * rho2 / one_minus))

    def log_p(j: int) -> float:
        return (
            math.lgamma(half_k + j)
            - math.lgamma(half_k)
            - math.lgamma(j + 1.0)
            + j * log_rho2
            + log_scale
        )

    def log_q(j: int) -> float:
        return (
            math.lgamma(half_k + j + 0.5)
            - math.lgamma(half_k)
            - math.lgamma(j + 1.5)
            + (j + 0.5) * log_rho2
            + log_scale
        )

    sum_p = _mixture_from_mode(
        start,
        log_p(start),
        lambda j: rho2 * (half_k + j) / (j + 1.0),
        lambda j: dist.beta_inc(j + 0.5, b, x),
    )
    sum_q = _mixture_from_mode(
        start,
        log_q(start),
        lambda j: rho2 * (half_k + j + 0.5) / (j + 1.5),
        lambda j: dist.beta_inc(j + 1.0, b, x),
    )
    sign = 1.0 if rho > 0 else -1.0
    return max(0.0, min(1.0, base + 0.5 * (sum_p + sign * sum_q)))


def r_cdf(c: float, rho: float, n: int) -> float:
    """CDF esatta del coefficiente di correlazione campionario (normale bivariata).

    ``n`` e la numerosita del campione (coppie), ``rho`` la correlazione vera.
    """

    if n < 3:
        raise PowerComputationError("la distribuzione di r richiede n >= 3")
    _check_rho(rho)
    if c <= -1.0:
        return 0.0
    if c >= 1.0:
        return 1.0
    if c < 0.0:
        return max(0.0, min(1.0, 1.0 - _r_cdf_nonnegative(-c, -rho, n)))
    return _r_cdf_nonnegative(c, rho, n)


def r_ppf(p: float, rho: float, n: int) -> float:
    """Quantile esatto di r per bisezione; per rho = 0 in forma chiusa via t."""

    if not 0.0 < p < 1.0:
        raise PowerComputationError(f"r_ppf richiede p in (0, 1); ricevuto {p!r}")
    if n < 3:
        raise PowerComputationError("la distribuzione di r richiede n >= 3")
    _check_rho(rho)
    if rho == 0.0:
        df = float(n - 2)
        t = dist.t_ppf(df, p)
        return t / math.sqrt(df + t * t)
    key = (float(p), float(rho), int(n))
    cached = _R_PPF_CACHE.get(key)
    if cached is not None:
        return cached
    low, high = -1.0, 1.0
    for _ in range(200):
        mid = 0.5 * (low + high)
        if r_cdf(mid, rho, n) < p:
            low = mid
        else:
            high = mid
        if high - low <= 1e-14:
            break
    value = 0.5 * (low + high)
    if len(_R_PPF_CACHE) >= _R_PPF_CACHE_MAX:
        del _R_PPF_CACHE[next(iter(_R_PPF_CACHE))]
    _R_PPF_CACHE[key] = value
    return value


def correlation_critical_values(
    n: int, rho0: float, alpha: float, two_sided: bool, upper: bool
) -> tuple[float | None, float | None]:
    """Valori critici (inferiore, superiore) di r sotto H0 rho = rho0."""

    if two_sided:
        return r_ppf(alpha / 2.0, rho0, n), r_ppf(1.0 - alpha / 2.0, rho0, n)
    if upper:
        return None, r_ppf(1.0 - alpha, rho0, n)
    return r_ppf(alpha, rho0, n), None


def _fisher_noncentrality(n: int, rho1: float, rho0: float) -> float:
    return abs(math.atanh(rho1) - math.atanh(rho0)) * math.sqrt(max(n - 3, 0))


def power_correlation(
    n: int,
    rho1: float,
    alpha: float,
    two_sided: bool,
    rho0: float = 0.0,
    method: CorrelationMethod = CorrelationMethod.EXACT,
) -> PowerResult:
    """Potenza del test su rho (H0 rho = rho0) nel modello normale bivariato.

    Con il metodo esatto ``critical_value`` e il valore critico di r dalla parte
    di H1 e ``noncentrality`` e la distanza standardizzata sulla scala z di Fisher
    (solo descrittiva); con Fisher z ``critical_value`` e il quantile normale.
    """

    _check_rho(rho1, "rho1")
    _check_rho(rho0, "rho0")
    if rho1 == rho0:
        raise PowerComputationError("rho1 = rho0: nessun effetto da pianificare")
    if not 0.0 < alpha < 1.0:
        raise PowerComputationError(f"alpha deve stare in (0, 1); ricevuto {alpha!r}")
    upper = rho1 > rho0
    if method is CorrelationMethod.FISHER_Z:
        if n < 4:
            raise PowerComputationError("l'approssimazione z di Fisher richiede n >= 4")
        nc = _fisher_noncentrality(n, rho1, rho0)
        if two_sided:
            crit = dist.norm_ppf(1.0 - alpha / 2.0)
            power = dist.norm_cdf(nc - crit) + dist.norm_cdf(-nc - crit)
        else:
            crit = dist.norm_ppf(1.0 - alpha)
            power = dist.norm_cdf(nc - crit)
        return PowerResult(
            power=max(0.0, min(1.0, power)),
            critical_value=crit,
            noncentrality=nc,
            df=(float(n - 3),),
        )
    if n < 3:
        raise PowerComputationError("il metodo esatto richiede n >= 3")
    lower_crit, upper_crit = correlation_critical_values(n, rho0, alpha, two_sided, upper)
    power = 0.0
    if lower_crit is not None:
        power += r_cdf(lower_crit, rho1, n)
    if upper_crit is not None:
        power += 1.0 - r_cdf(upper_crit, rho1, n)
    crit_h1 = upper_crit if upper else lower_crit
    assert crit_h1 is not None
    return PowerResult(
        power=max(0.0, min(1.0, power)),
        critical_value=crit_h1,
        noncentrality=_fisher_noncentrality(n, rho1, rho0),
        df=(float(n - 2),),
    )


def solve_n_correlation(
    rho1: float,
    alpha: float,
    target_power: float,
    two_sided: bool,
    rho0: float = 0.0,
    method: CorrelationMethod = CorrelationMethod.EXACT,
) -> SolveResult:
    """Minimo N (coppie) con potenza >= target per il test su rho."""

    _check_alpha_power(alpha, target_power)

    def sufficient(n: int) -> bool:
        return power_correlation(n, rho1, alpha, two_sided, rho0, method).power >= target_power

    start = 4 if method is CorrelationMethod.FISHER_Z else 3
    n = solve_minimum_n(sufficient, start, maximum=10_000_000)
    result = power_correlation(n, rho1, alpha, two_sided, rho0, method)
    return SolveResult(
        n_per_group=(n,),
        n_total=n,
        achieved_power=result.power,
        critical_value=result.critical_value,
        noncentrality=result.noncentrality,
        df=result.df,
    )


# ---------------- ANCOVA a effetti fissi ----------------

ANCOVA_CONVENTION = (
    "ANCOVA a effetti fissi: lambda = f^2 N, df1 = k - 1 (o df del contrasto dichiarato), "
    "df2 = N - k - covariate; f sulla deviazione standard residua dopo le covariate; "
    "N arrotondato a gruppi bilanciati. Potenza condizionata alle covariate: con covariate "
    "casuali, pochi animali e più covariate la potenza reale del test F è un po' più bassa."
)


def _ancova_df1(n_groups: int, numerator_df: int | None) -> int:
    if n_groups < 2:
        raise PowerComputationError("ANCOVA richiede almeno 2 gruppi")
    df1 = n_groups - 1 if numerator_df is None else numerator_df
    if df1 < 1:
        raise PowerComputationError("il df del numeratore deve essere >= 1")
    return df1


def power_ancova(
    n_total: int,
    n_groups: int,
    n_covariates: int,
    f: float,
    alpha: float,
    numerator_df: int | None = None,
) -> PowerResult:
    """Potenza ANCOVA: lambda = N f^2, df2 = N - k - c (G*Power 3.1)."""

    if f <= 0:
        raise PowerComputationError(f"f deve essere > 0; ricevuto {f!r}")
    if n_covariates < 0:
        raise PowerComputationError("il numero di covariate deve essere >= 0")
    df1 = _ancova_df1(n_groups, numerator_df)
    df2 = n_total - n_groups - n_covariates
    if df2 < 1:
        raise PowerComputationError("N deve superare gruppi + covariate")
    lam = n_total * f * f
    power, crit = dist.f_power_from_lambda(float(df1), float(df2), lam, alpha)
    return PowerResult(
        power=power, critical_value=crit, noncentrality=lam, df=(float(df1), float(df2))
    )


def _solve_balanced_total(
    n_groups: int,
    minimum_per_group: int,
    power_of_total: Callable[[int], PowerResult],
    target_power: float,
) -> tuple[int, PowerResult]:
    """Minimo N = n * k (gruppi bilanciati) con potenza >= target."""

    def sufficient(per_group: int) -> bool:
        return power_of_total(per_group * n_groups).power >= target_power

    per_group = solve_minimum_n(sufficient, minimum_per_group)
    total = per_group * n_groups
    return per_group, power_of_total(total)


def solve_n_ancova(
    n_groups: int,
    n_covariates: int,
    f: float,
    alpha: float,
    target_power: float,
    numerator_df: int | None = None,
) -> SolveResult:
    """Minimo N bilanciato (multiplo di k) per l'effetto ANCOVA."""

    _check_alpha_power(alpha, target_power)
    _ancova_df1(n_groups, numerator_df)
    minimum = max(2, math.ceil((n_groups + n_covariates + 1) / n_groups))
    per_group, result = _solve_balanced_total(
        n_groups,
        minimum,
        lambda total: power_ancova(total, n_groups, n_covariates, f, alpha, numerator_df),
        target_power,
    )
    return SolveResult(
        n_per_group=tuple([per_group] * n_groups),
        n_total=per_group * n_groups,
        achieved_power=result.power,
        critical_value=result.critical_value,
        noncentrality=result.noncentrality,
        df=result.df,
    )


# ---------------- ANOVA a misure ripetute (convenzione G*Power 3.1) ----------------


class RmEffect(StrEnum):
    """Effetto testato nell'ANOVA a misure ripetute."""

    WITHIN = "WITHIN"
    BETWEEN = "BETWEEN"
    INTERACTION = "INTERACTION"


RM_CONVENTION = (
    "ANOVA a misure ripetute, convenzione di default di G*Power 3.1 ('as in GPower 3.0'): "
    "f sulla deviazione standard delle singole misure, simmetria composta con correlazione "
    "rho tra misure, correzione epsilon su lambda e df degli effetti within/interazione. "
    "between: lambda = f^2 N m / (1 + (m-1) rho); within e interazione: "
    "lambda = f^2 N m eps / (1 - rho). Altre convenzioni ('as in SPSS', 'as in Cohen "
    "1988') danno N diversi per lo stesso f. Con eps < 1 la formula può essere ottimistica "
    "rispetto al test con correzione di Greenhouse-Geisser stimata dai dati."
)


def rm_anova_parameters(
    effect: RmEffect,
    n_total: int,
    n_groups: int,
    n_measurements: int,
    correlation: float,
    epsilon: float,
    f: float,
) -> tuple[float, float, float]:
    """(lambda, df1, df2) dell'effetto RM-ANOVA nella convenzione dichiarata."""

    if f <= 0:
        raise PowerComputationError(f"f deve essere > 0; ricevuto {f!r}")
    m = n_measurements
    k = n_groups
    if m < 2:
        raise PowerComputationError("servono almeno 2 misure ripetute")
    if k < 1:
        raise PowerComputationError("servono almeno 1 gruppo")
    if effect is not RmEffect.WITHIN and k < 2:
        raise PowerComputationError("effetto between/interazione richiede almeno 2 gruppi")
    if not -1.0 / (m - 1) < correlation < 1.0:
        raise PowerComputationError(
            "la correlazione tra misure deve stare in (-1/(m-1), 1) per la simmetria composta"
        )
    if not 1.0 / (m - 1) - 1e-12 <= epsilon <= 1.0:
        raise PowerComputationError("epsilon di non sfericità deve stare in [1/(m-1), 1]")
    if n_total <= k:
        raise PowerComputationError("N deve superare il numero di gruppi")
    if effect is RmEffect.BETWEEN:
        lam = f * f * n_total * m / (1.0 + (m - 1) * correlation)
        return lam, float(k - 1), float(n_total - k)
    lam = f * f * n_total * m * epsilon / (1.0 - correlation)
    df2 = (n_total - k) * (m - 1) * epsilon
    if effect is RmEffect.WITHIN:
        return lam, (m - 1) * epsilon, df2
    return lam, (k - 1) * (m - 1) * epsilon, df2


def power_rm_anova(
    effect: RmEffect,
    n_total: int,
    n_groups: int,
    n_measurements: int,
    correlation: float,
    epsilon: float,
    f: float,
    alpha: float,
) -> PowerResult:
    """Potenza dell'effetto RM-ANOVA via F noncentrale (convenzione G*Power 3.1)."""

    lam, df1, df2 = rm_anova_parameters(
        effect, n_total, n_groups, n_measurements, correlation, epsilon, f
    )
    power, crit = dist.f_power_from_lambda(df1, df2, lam, alpha)
    return PowerResult(power=power, critical_value=crit, noncentrality=lam, df=(df1, df2))


def solve_n_rm_anova(
    effect: RmEffect,
    n_groups: int,
    n_measurements: int,
    correlation: float,
    epsilon: float,
    f: float,
    alpha: float,
    target_power: float,
) -> SolveResult:
    """Minimo N bilanciato (multiplo di k) per l'effetto RM-ANOVA."""

    _check_alpha_power(alpha, target_power)
    per_group, result = _solve_balanced_total(
        n_groups,
        2,
        lambda total: power_rm_anova(
            effect, total, n_groups, n_measurements, correlation, epsilon, f, alpha
        ),
        target_power,
    )
    return SolveResult(
        n_per_group=tuple([per_group] * n_groups),
        n_total=per_group * n_groups,
        achieved_power=result.power,
        critical_value=result.critical_value,
        noncentrality=result.noncentrality,
        df=result.df,
    )


# ---------------- Test di rango: metodo A.R.E. ----------------


class ParentDistribution(StrEnum):
    """Distribuzione madre per l'efficienza relativa asintotica (A.R.E.)."""

    NORMAL = "NORMAL"
    LOGISTIC = "LOGISTIC"
    LAPLACE = "LAPLACE"
    MIN_ARE = "MIN_ARE"


#: A.R.E. del test di rango rispetto al t test per distribuzione madre.
ARE_BY_PARENT: dict[ParentDistribution, float] = {
    ParentDistribution.NORMAL: 3.0 / math.pi,
    ParentDistribution.LOGISTIC: math.pi**2 / 9.0,
    ParentDistribution.LAPLACE: 1.5,
    ParentDistribution.MIN_ARE: 0.864,
}

RANK_CONVENTION = (
    "Metodo A.R.E.: il test di rango con N unità ha la potenza del t test con ARE * N "
    "unità (t noncentrale con delta = d sqrt(ARE n1 n2/(n1+n2)), df = ARE (n1+n2) - 2; "
    "signed-rank: delta = dz sqrt(ARE n), df = ARE n - 1). ARE: normale 3/pi, logistica "
    "pi^2/9, Laplace 3/2, minimo 0.864. Approssimazione asintotica: con distribuzioni a "
    "code pesanti (es. Laplace) e pochi animali può essere ottimistica; il minimo 0.864 è "
    "la scelta prudente."
)


def _check_are(are: float) -> None:
    if not 0.0 < are <= 10.0:
        raise PowerComputationError("ARE deve stare in (0, 10]")


def power_wilcoxon_mann_whitney(
    n1: int, n2: int, d: float, alpha: float, two_sided: bool, are: float
) -> PowerResult:
    """Potenza WMW con il metodo A.R.E. (t noncentrale su ARE * N unita)."""

    _check_are(are)
    if d <= 0:
        raise PowerComputationError(f"d deve essere > 0; ricevuto {d!r}")
    if n1 < 2 or n2 < 2:
        raise PowerComputationError("n1, n2 >= 2")
    delta = d * math.sqrt(are * n1 * n2 / (n1 + n2))
    df = are * (n1 + n2) - 2.0
    if df <= 0:
        raise PowerComputationError("ARE * N troppo piccolo: df <= 0")
    power, crit = dist.t_power_from_delta(df, delta, alpha, two_sided)
    return PowerResult(power=power, critical_value=crit, noncentrality=delta, df=(df,))


def solve_n_wilcoxon_mann_whitney(
    d: float,
    alpha: float,
    target_power: float,
    two_sided: bool,
    are: float,
    allocation_ratio: float = 1.0,
) -> SolveResult:
    """Minimo n1 con n2 = ceil(ratio * n1) per WMW (metodo A.R.E.)."""

    _check_alpha_power(alpha, target_power)
    if allocation_ratio <= 0:
        raise PowerComputationError("allocation_ratio deve essere > 0")

    def pair(n1: int) -> tuple[int, int]:
        return n1, max(2, math.ceil(allocation_ratio * n1 - 1e-9))

    def sufficient(n1: int) -> bool:
        first, second = pair(n1)
        if are * (first + second) - 2.0 <= 0:
            return False
        return (
            power_wilcoxon_mann_whitney(first, second, d, alpha, two_sided, are).power
            >= target_power
        )

    n1, n2 = pair(solve_minimum_n(sufficient, 2))
    result = power_wilcoxon_mann_whitney(n1, n2, d, alpha, two_sided, are)
    return SolveResult(
        n_per_group=(n1, n2),
        n_total=n1 + n2,
        achieved_power=result.power,
        critical_value=result.critical_value,
        noncentrality=result.noncentrality,
        df=result.df,
    )


def power_wilcoxon_signed_rank(
    n: int, dz: float, alpha: float, two_sided: bool, are: float
) -> PowerResult:
    """Potenza signed-rank con il metodo A.R.E. (delta = dz sqrt(ARE n))."""

    _check_are(are)
    if dz <= 0:
        raise PowerComputationError(f"dz deve essere > 0; ricevuto {dz!r}")
    if n < 2:
        raise PowerComputationError("n >= 2")
    delta = dz * math.sqrt(are * n)
    df = are * n - 1.0
    if df <= 0:
        raise PowerComputationError("ARE * n troppo piccolo: df <= 0")
    power, crit = dist.t_power_from_delta(df, delta, alpha, two_sided)
    return PowerResult(power=power, critical_value=crit, noncentrality=delta, df=(df,))


def solve_n_wilcoxon_signed_rank(
    dz: float, alpha: float, target_power: float, two_sided: bool, are: float
) -> SolveResult:
    """Minimo numero di coppie per il signed-rank (metodo A.R.E.)."""

    _check_alpha_power(alpha, target_power)

    def sufficient(n: int) -> bool:
        if are * n - 1.0 <= 0:
            return False
        return power_wilcoxon_signed_rank(n, dz, alpha, two_sided, are).power >= target_power

    n = solve_minimum_n(sufficient, 2)
    result = power_wilcoxon_signed_rank(n, dz, alpha, two_sided, are)
    return SolveResult(
        n_per_group=(n,),
        n_total=n,
        achieved_power=result.power,
        critical_value=result.critical_value,
        noncentrality=result.noncentrality,
        df=result.df,
    )


# ---------------- Log-rank: eventi di Schoenfeld ----------------

LOGRANK_CONVENTION = (
    "Log-rank, formula di Schoenfeld: eventi D = (z_crit + z_potenza)^2 / (p1 p2 ln(HR)^2); "
    "N = D / probabilità di evento complessiva dichiarata (accrual e follow-up riassunti in "
    "quella probabilità); potenza senza il termine della coda opposta. Approssimazione "
    "per grandi campioni con rischi proporzionali."
)


@dataclass(frozen=True, slots=True)
class LogrankSolveResult:
    """N e eventi per il log-rank (Schoenfeld)."""

    n_per_group: tuple[int, int]
    n_total: int
    required_events: int
    expected_events: float
    achieved_power: float
    critical_value: float
    noncentrality: float
    df: tuple[float, ...] = ()


def _logrank_inputs(hazard_ratio: float, event_probability: float) -> float:
    if hazard_ratio <= 0:
        raise PowerComputationError("hazard_ratio deve essere > 0")
    log_hr = math.log(hazard_ratio)
    if log_hr == 0.0:
        raise PowerComputationError("hazard_ratio = 1: nessun effetto da pianificare")
    if not 0.0 < event_probability <= 1.0:
        raise PowerComputationError("event_probability deve stare in (0, 1]")
    return abs(log_hr)


def _z_crit(alpha: float, two_sided: bool) -> float:
    return dist.norm_ppf(1.0 - alpha / 2.0) if two_sided else dist.norm_ppf(1.0 - alpha)


def schoenfeld_events(
    hazard_ratio: float,
    alpha: float,
    target_power: float,
    two_sided: bool,
    allocation_ratio: float = 1.0,
) -> float:
    """Eventi richiesti (non arrotondati) dalla formula di Schoenfeld."""

    _check_alpha_power(alpha, target_power)
    log_hr = _logrank_inputs(hazard_ratio, 1.0)
    if allocation_ratio <= 0:
        raise PowerComputationError("allocation_ratio deve essere > 0")
    p1 = 1.0 / (1.0 + allocation_ratio)
    p2 = 1.0 - p1
    z = _z_crit(alpha, two_sided) + dist.norm_ppf(target_power)
    return z * z / (p1 * p2 * log_hr * log_hr)


def power_logrank(
    n1: int,
    n2: int,
    hazard_ratio: float,
    event_probability: float,
    alpha: float,
    two_sided: bool,
) -> PowerResult:
    """Potenza del log-rank (Schoenfeld) con eventi attesi N * P(evento)."""

    log_hr = _logrank_inputs(hazard_ratio, event_probability)
    if n1 < 1 or n2 < 1:
        raise PowerComputationError("n1, n2 >= 1")
    total = n1 + n2
    events = total * event_probability
    share = n1 / total
    nc = log_hr * math.sqrt(events * share * (1.0 - share))
    crit = _z_crit(alpha, two_sided)
    return PowerResult(
        power=max(0.0, min(1.0, dist.norm_cdf(nc - crit))),
        critical_value=crit,
        noncentrality=nc,
        df=(),
    )


def solve_n_logrank(
    hazard_ratio: float,
    event_probability: float,
    alpha: float,
    target_power: float,
    two_sided: bool,
    allocation_ratio: float = 1.0,
) -> LogrankSolveResult:
    """Eventi richiesti (Schoenfeld) e minimo n1 con n2 = ceil(ratio * n1)."""

    raw_events = schoenfeld_events(hazard_ratio, alpha, target_power, two_sided, allocation_ratio)
    _logrank_inputs(hazard_ratio, event_probability)

    def pair(n1: int) -> tuple[int, int]:
        return n1, max(1, math.ceil(allocation_ratio * n1 - 1e-9))

    def sufficient(n1: int) -> bool:
        first, second = pair(n1)
        return (
            power_logrank(first, second, hazard_ratio, event_probability, alpha, two_sided).power
            >= target_power
        )

    n1, n2 = pair(solve_minimum_n(sufficient, 1))
    result = power_logrank(n1, n2, hazard_ratio, event_probability, alpha, two_sided)
    return LogrankSolveResult(
        n_per_group=(n1, n2),
        n_total=n1 + n2,
        required_events=math.ceil(raw_events - 1e-9),
        expected_events=(n1 + n2) * event_probability,
        achieved_power=result.power,
        critical_value=result.critical_value,
        noncentrality=result.noncentrality,
    )


__all__ = [
    "ANCOVA_CONVENTION",
    "ARE_BY_PARENT",
    "CORRELATION_CONVENTION",
    "LOGRANK_CONVENTION",
    "MAX_ABS_RHO",
    "RANK_CONVENTION",
    "RM_CONVENTION",
    "CorrelationMethod",
    "LogrankSolveResult",
    "ParentDistribution",
    "RmEffect",
    "correlation_critical_values",
    "power_ancova",
    "power_correlation",
    "power_logrank",
    "power_rm_anova",
    "power_wilcoxon_mann_whitney",
    "power_wilcoxon_signed_rank",
    "r_cdf",
    "r_ppf",
    "rm_anova_parameters",
    "schoenfeld_events",
    "solve_n_ancova",
    "solve_n_correlation",
    "solve_n_logrank",
    "solve_n_rm_anova",
    "solve_n_wilcoxon_mann_whitney",
    "solve_n_wilcoxon_signed_rank",
]
