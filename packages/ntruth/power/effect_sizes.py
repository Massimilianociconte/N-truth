"""Convertitori di effect size per la pianificazione (stdlib, deterministici).

Ogni funzione restituisce un ``EffectSizeResult`` con valore, nome della
formula (IT/EN), formula esplicita e avvisi. Nessun valore viene inferito: gli
input sono riassunti dichiarati dall'utente (medie, SD, statistiche, tabelle).

Opzione conservativa per i dati pilota: la SD del pilota viene gonfiata al suo
limite superiore di confidenza unilaterale, ``s * sqrt((n-1) / chi2_{1-gamma, n-1})``
con ``chi2_{1-gamma, n-1}`` il quantile inferiore (Browne 1995, Stat Med
14:1933-1940), oppure si usa il limite inferiore dell'intervallo di confidenza di
d ottenuto invertendo la t noncentrale. Gli effetti di pilota e letteratura sono
in media sovrastimati (bias di pubblicazione): l'avviso e sempre presente.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from enum import StrEnum

from pydantic import Field

from ntruth.power import distributions as dist
from ntruth.power.errors import PowerComputationError
from ntruth.power.messages import INFLATED_SOURCE, BilingualText
from ntruth.schemas.core import FrozenModel


class EffectSizeResult(FrozenModel):
    """Effect size calcolato con formula e avvisi espliciti."""

    value: float
    planning_value: float = Field(ge=0, description="Valore assoluto da usare nel piano.")
    scale: str = Field(min_length=1, max_length=16)
    method: str = Field(min_length=1, max_length=64)
    formula: str = Field(min_length=1, max_length=400)
    formula_name: BilingualText
    warnings: tuple[BilingualText, ...] = ()
    details: dict[str, float] = Field(default_factory=dict)


def _t(it: str, en: str) -> BilingualText:
    return BilingualText(it=it, en=en)


def _result(
    value: float,
    scale: str,
    method: str,
    formula: str,
    name: BilingualText,
    warnings: Sequence[BilingualText] = (),
    details: dict[str, float] | None = None,
) -> EffectSizeResult:
    if not math.isfinite(value):
        raise PowerComputationError("effect size non finito: controllare gli input")
    # Avviso sul bias di pubblicazione sempre presente: ogni effetto calcolato da
    # dati osservati (pilota, letteratura) tende a essere sovrastimato.
    if INFLATED_SOURCE not in warnings:
        warnings = (*warnings, INFLATED_SOURCE)
    return EffectSizeResult(
        value=value,
        planning_value=abs(value),
        scale=scale,
        method=method,
        formula=formula,
        formula_name=name,
        warnings=tuple(warnings),
        details=details or {},
    )


def _positive(value: float, name: str) -> None:
    if not (math.isfinite(value) and value > 0):
        raise PowerComputationError(f"{name} deve essere > 0")


def _count(value: int, name: str, minimum: int = 2) -> None:
    if value < minimum:
        raise PowerComputationError(f"{name} deve essere >= {minimum}")


_NEGATIVE = _t(
    "Valore negativo: per la pianificazione conta la grandezza (valore assoluto); il segno "
    "indica il verso dell'effetto.",
    "Negative value: planning uses the magnitude (absolute value); the sign gives the "
    "direction of the effect.",
)
_SMALL_SAMPLE = _t(
    "Stima da un campione piccolo: molto imprecisa. Valuta l'opzione conservativa.",
    "Estimate from a small sample: very imprecise. Consider the conservative option.",
)


def _sign_warnings(value: float, n_total: int | None = None) -> list[BilingualText]:
    warnings = [_NEGATIVE] if value < 0 else []
    if n_total is not None and n_total < 20:
        warnings.append(_SMALL_SAMPLE)
    return warnings


# ---------------- d, g, dz ----------------


def pooled_sd(sd1: float, sd2: float, n1: int, n2: int) -> float:
    """SD pooled: sqrt(((n1-1) s1^2 + (n2-1) s2^2) / (n1 + n2 - 2))."""

    _positive(sd1, "sd1")
    _positive(sd2, "sd2")
    _count(n1, "n1")
    _count(n2, "n2")
    return math.sqrt(((n1 - 1) * sd1 * sd1 + (n2 - 1) * sd2 * sd2) / (n1 + n2 - 2))


def d_from_means(
    mean1: float, mean2: float, sd1: float, sd2: float, n1: int, n2: int
) -> EffectSizeResult:
    """d di Cohen da due medie, due SD e due n (SD pooled)."""

    sp = pooled_sd(sd1, sd2, n1, n2)
    value = (mean1 - mean2) / sp
    warnings = _sign_warnings(value, n1 + n2)
    ratio = max(sd1, sd2) / min(sd1, sd2)
    if ratio > 2.0:
        warnings.append(
            _t(
                f"Le SD differiscono molto (rapporto {ratio:.1f}): la SD pooled assume "
                "varianze simili.",
                f"The SDs differ a lot (ratio {ratio:.1f}): the pooled SD assumes similar "
                "variances.",
            )
        )
    return _result(
        value,
        "d",
        "D_FROM_MEANS_POOLED_SD",
        "d = (m1 - m2) / sqrt(((n1-1) s1^2 + (n2-1) s2^2) / (n1 + n2 - 2))",
        _t("d di Cohen da medie e SD (SD pooled)", "Cohen's d from means and SDs (pooled SD)"),
        warnings,
        {"pooled_sd": sp},
    )


def hedges_correction(df: float) -> float:
    """Fattore J esatto di Hedges: Gamma(df/2) / (sqrt(df/2) Gamma((df-1)/2))."""

    if df <= 1:
        raise PowerComputationError("la correzione di Hedges richiede df > 1")
    return math.exp(math.lgamma(df / 2.0) - 0.5 * math.log(df / 2.0) - math.lgamma((df - 1) / 2.0))


def hedges_g(d: float, n1: int, n2: int) -> EffectSizeResult:
    """g di Hedges: d corretto per piccoli campioni con il fattore J esatto."""

    _count(n1, "n1")
    _count(n2, "n2")
    df = float(n1 + n2 - 2)
    j = hedges_correction(df)
    value = j * d
    return _result(
        value,
        "d",
        "HEDGES_G_EXACT_J",
        "g = J * d, J = Gamma(df/2) / (sqrt(df/2) Gamma((df-1)/2)), df = n1 + n2 - 2",
        _t(
            "g di Hedges (correzione esatta per piccoli campioni)",
            "Hedges' g (exact small-sample correction)",
        ),
        _sign_warnings(value),
        {"j": j, "j_approx": 1.0 - 3.0 / (4.0 * df - 1.0), "df": df},
    )


def d_from_t(t: float, n1: int, n2: int) -> EffectSizeResult:
    """d da una t indipendente e dalle due n: d = t sqrt(1/n1 + 1/n2)."""

    _count(n1, "n1")
    _count(n2, "n2")
    value = t * math.sqrt(1.0 / n1 + 1.0 / n2)
    return _result(
        value,
        "d",
        "D_FROM_INDEPENDENT_T",
        "d = t * sqrt(1/n1 + 1/n2)",
        _t("d da t per campioni indipendenti", "d from an independent-samples t"),
        _sign_warnings(value, n1 + n2),
    )


def dz_from_paired_t(t: float, n: int) -> EffectSizeResult:
    """dz da una t appaiata e dal numero di coppie: dz = t / sqrt(n)."""

    _count(n, "n")
    value = t / math.sqrt(n)
    return _result(
        value,
        "dz",
        "DZ_FROM_PAIRED_T",
        "dz = t / sqrt(n)",
        _t("dz da t appaiata", "dz from a paired t"),
        _sign_warnings(value, n),
    )


def dz_from_differences(mean_difference: float, sd_difference: float) -> EffectSizeResult:
    """dz da media e SD delle differenze appaiate."""

    _positive(sd_difference, "sd_difference")
    value = mean_difference / sd_difference
    return _result(
        value,
        "dz",
        "DZ_FROM_DIFFERENCES",
        "dz = mean(diff) / sd(diff)",
        _t("dz da media e SD delle differenze", "dz from mean and SD of the differences"),
        _sign_warnings(value),
    )


def dz_from_d_and_correlation(d: float, correlation: float) -> EffectSizeResult:
    """dz da d e correlazione pre-post: dz = d / sqrt(2 (1 - r))."""

    if not -1.0 < correlation < 1.0:
        raise PowerComputationError("la correlazione pre-post deve stare in (-1, 1)")
    value = d / math.sqrt(2.0 * (1.0 - correlation))
    return _result(
        value,
        "dz",
        "DZ_FROM_D_AND_R",
        "dz = d / sqrt(2 (1 - r))",
        _t("dz da d e correlazione pre-post", "dz from d and the pre-post correlation"),
        [
            *_sign_warnings(value),
            _t(
                "Assume SD uguali prima e dopo; la correlazione pre-post va dichiarata, "
                "non indovinata (cambia molto dz).",
                "Assumes equal SDs before and after; the pre-post correlation must be "
                "declared, not guessed (it changes dz a lot).",
            ),
        ],
    )


# ---------------- f, f2 ----------------


def f_from_means(
    means: Sequence[float], sd: float, ns: Sequence[int] | None = None
) -> EffectSizeResult:
    """f da k medie e SD comune: f = sigma_m / sigma (medie pesate se ``ns``)."""

    _positive(sd, "sd")
    k = len(means)
    if k < 2:
        raise PowerComputationError("servono almeno 2 medie")
    if ns is not None:
        if len(ns) != k or any(n < 1 for n in ns):
            raise PowerComputationError("ns deve avere una n >= 1 per ogni media")
        total = float(sum(ns))
        grand = sum(n * m for n, m in zip(ns, means, strict=True)) / total
        sigma_m = math.sqrt(
            sum(n * (m - grand) ** 2 for n, m in zip(ns, means, strict=True)) / total
        )
    else:
        grand = sum(means) / k
        sigma_m = math.sqrt(sum((m - grand) ** 2 for m in means) / k)
    value = sigma_m / sd
    return _result(
        value,
        "f",
        "F_FROM_MEANS",
        "f = sqrt(sum n_i (m_i - m)^2 / N) / sd",
        _t("f da k medie e SD comune", "f from k means and a common SD"),
        [],
        {"sigma_m": sigma_m, "grand_mean": grand},
    )


def f_from_eta_squared(eta_squared: float, partial: bool = False) -> EffectSizeResult:
    """f da eta^2 (o eta^2 parziale): f = sqrt(eta^2 / (1 - eta^2))."""

    if not 0.0 < eta_squared < 1.0:
        raise PowerComputationError("eta^2 deve stare in (0, 1)")
    value = math.sqrt(eta_squared / (1.0 - eta_squared))
    warnings: list[BilingualText] = []
    if partial:
        warnings.append(
            _t(
                "Eta^2 parziale: nei disegni a misure ripetute il valore riportato da SPSS "
                "non corrisponde a f nella convenzione di default di G*Power; dichiara la "
                "convenzione.",
                "Partial eta^2: in repeated-measures designs the value reported by SPSS does "
                "not match f in G*Power's default convention; state the convention.",
            )
        )
    return _result(
        value,
        "f",
        "F_FROM_PARTIAL_ETA2" if partial else "F_FROM_ETA2",
        "f = sqrt(eta2 / (1 - eta2))",
        _t(
            "f da eta^2 parziale" if partial else "f da eta^2",
            "f from partial eta^2" if partial else "f from eta^2",
        ),
        warnings,
    )


def f2_from_r_squared(r_squared: float) -> EffectSizeResult:
    """f2 da R^2: f2 = R^2 / (1 - R^2)."""

    if not 0.0 < r_squared < 1.0:
        raise PowerComputationError("R^2 deve stare in (0, 1)")
    return _result(
        r_squared / (1.0 - r_squared),
        "f2",
        "F2_FROM_R2",
        "f2 = R2 / (1 - R2)",
        _t("f2 da R^2", "f2 from R^2"),
    )


def f2_from_r_squared_change(r_squared_full: float, r_squared_reduced: float) -> EffectSizeResult:
    """f2 dell'incremento: (R^2 pieno - R^2 ridotto) / (1 - R^2 pieno)."""

    if not 0.0 <= r_squared_reduced < r_squared_full < 1.0:
        raise PowerComputationError("serve 0 <= R^2 ridotto < R^2 pieno < 1")
    return _result(
        (r_squared_full - r_squared_reduced) / (1.0 - r_squared_full),
        "f2",
        "F2_FROM_R2_CHANGE",
        "f2 = (R2_full - R2_reduced) / (1 - R2_full)",
        _t("f2 dall'incremento di R^2", "f2 from the R^2 change"),
    )


# ---------------- w ----------------


def _proportions(values: Sequence[float], name: str) -> list[float]:
    if len(values) < 2 or any(not math.isfinite(v) or v < 0 for v in values):
        raise PowerComputationError(f"{name}: servono almeno 2 valori >= 0")
    total = sum(values)
    if total <= 0:
        raise PowerComputationError(f"{name}: somma nulla")
    if abs(total - 1.0) > 1e-6:
        raise PowerComputationError(f"{name}: le proporzioni devono sommare a 1")
    return list(values)


def w_from_proportions(expected: Sequence[float], null: Sequence[float]) -> EffectSizeResult:
    """w (bonta di adattamento): sqrt(sum (p1 - p0)^2 / p0)."""

    p1 = _proportions(expected, "expected")
    p0 = _proportions(null, "null")
    if len(p1) != len(p0):
        raise PowerComputationError("expected e null devono avere la stessa lunghezza")
    if any(value <= 0 for value in p0):
        raise PowerComputationError("le proporzioni sotto H0 devono essere > 0")
    value = math.sqrt(sum((a - b) ** 2 / b for a, b in zip(p1, p0, strict=True)))
    return _result(
        value,
        "w",
        "W_FROM_PROPORTIONS",
        "w = sqrt(sum (p1_i - p0_i)^2 / p0_i)",
        _t("w da proporzioni attese e sotto H0", "w from expected and null proportions"),
        details={"df": float(len(p1) - 1)},
    )


def w_from_table(table: Sequence[Sequence[float]]) -> EffectSizeResult:
    """w da una tabella r x c di proporzioni congiunte sotto H1 (H0: margini indipendenti).

    Accetta anche conteggi: la tabella viene normalizzata a somma 1.
    """

    rows = len(table)
    if rows < 2 or any(len(row) != len(table[0]) for row in table) or len(table[0]) < 2:
        raise PowerComputationError("serve una tabella rettangolare almeno 2 x 2")
    cells = [float(value) for row in table for value in row]
    if any(not math.isfinite(value) or value < 0 for value in cells):
        raise PowerComputationError("la tabella richiede valori >= 0")
    total = sum(cells)
    if total <= 0:
        raise PowerComputationError("tabella vuota")
    cols = len(table[0])
    p = [[float(table[i][j]) / total for j in range(cols)] for i in range(rows)]
    row_m = [sum(p[i]) for i in range(rows)]
    col_m = [sum(p[i][j] for i in range(rows)) for j in range(cols)]
    if any(value <= 0 for value in (*row_m, *col_m)):
        raise PowerComputationError("ogni riga e colonna deve avere margine > 0")
    value = math.sqrt(
        sum(
            (p[i][j] - row_m[i] * col_m[j]) ** 2 / (row_m[i] * col_m[j])
            for i in range(rows)
            for j in range(cols)
        )
    )
    return _result(
        value,
        "w",
        "W_FROM_CONTINGENCY_TABLE",
        "w = sqrt(sum (p_ij - p_i. p_.j)^2 / (p_i. p_.j))",
        _t(
            "w da tabella di contingenza di proporzioni",
            "w from a contingency table of proportions",
        ),
        details={"df": float((rows - 1) * (cols - 1))},
    )


# ---------------- r <-> d ----------------


def _allocation_factor(n1: int | None, n2: int | None) -> float:
    if n1 is None and n2 is None:
        return 4.0
    if n1 is None or n2 is None:
        raise PowerComputationError("indicare entrambe le n o nessuna")
    _count(n1, "n1", 1)
    _count(n2, "n2", 1)
    return (n1 + n2) ** 2 / (n1 * n2)


def d_from_r(r: float, n1: int | None = None, n2: int | None = None) -> EffectSizeResult:
    """d da r (punto-biseriale): d = r sqrt(a) / sqrt(1 - r^2), a = (n1+n2)^2/(n1 n2)."""

    if not -1.0 < r < 1.0:
        raise PowerComputationError("r deve stare in (-1, 1)")
    a = _allocation_factor(n1, n2)
    value = r * math.sqrt(a) / math.sqrt(1.0 - r * r)
    return _result(
        value,
        "d",
        "D_FROM_R",
        "d = r sqrt(a) / sqrt(1 - r^2), a = (n1 + n2)^2 / (n1 n2) (4 con gruppi uguali)",
        _t("d da r", "d from r"),
        _sign_warnings(value),
        {"a": a},
    )


def r_from_d(d: float, n1: int | None = None, n2: int | None = None) -> EffectSizeResult:
    """r da d: r = d / sqrt(d^2 + a), a = (n1+n2)^2/(n1 n2)."""

    a = _allocation_factor(n1, n2)
    value = d / math.sqrt(d * d + a)
    return _result(
        value,
        "r",
        "R_FROM_D",
        "r = d / sqrt(d^2 + a), a = (n1 + n2)^2 / (n1 n2) (4 con gruppi uguali)",
        _t("r da d", "r from d"),
        _sign_warnings(value),
        {"a": a},
    )


# ---------------- Dati pilota: opzione conservativa ----------------

_PILOT = _t(
    "Effetto o SD da uno studio pilota: stime molto incerte con pochi animali.",
    "Effect or SD from a pilot study: very uncertain estimates with few animals.",
)


def pilot_sd_upper_limit(sd: float, n: int, confidence: float = 0.8) -> EffectSizeResult:
    """Limite superiore unilaterale della SD del pilota (Browne 1995).

    ``s_UCL = s sqrt((n - 1) / chi2_{1-confidence, n-1})``, con il quantile
    inferiore della chi2. Il livello di confidenza e una scelta dell'utente.
    """

    _positive(sd, "sd")
    _count(n, "n")
    if not 0.5 <= confidence < 1.0:
        raise PowerComputationError("confidence deve stare in [0.5, 1)")
    df = float(n - 1)
    quantile = dist.chi2_ppf(df, 1.0 - confidence)
    value = sd * math.sqrt(df / quantile)
    return _result(
        value,
        "sd",
        "PILOT_SD_UPPER_CONFIDENCE_LIMIT",
        "s_UCL = s * sqrt((n - 1) / chi2_{1 - confidence, n - 1})",
        _t(
            f"SD del pilota al limite superiore di confidenza {confidence:.0%}",
            f"Pilot SD at its {confidence:.0%} upper confidence limit",
        ),
        [_PILOT, INFLATED_SOURCE],
        {"inflation_factor": value / sd, "chi2_quantile": quantile, "df": df},
    )


def pilot_conservative_d(
    raw_difference: float, sd: float, n: int, confidence: float = 0.8
) -> EffectSizeResult:
    """d conservativo: differenza grezza dichiarata / SD al limite superiore."""

    if raw_difference == 0 or not math.isfinite(raw_difference):
        raise PowerComputationError("la differenza grezza deve essere diversa da 0")
    upper = pilot_sd_upper_limit(sd, n, confidence)
    value = raw_difference / upper.value
    return _result(
        value,
        "d",
        "PILOT_CONSERVATIVE_D",
        "d = difference / s_UCL",
        _t(
            "d conservativo con SD del pilota al limite superiore",
            "Conservative d with the pilot SD at its upper limit",
        ),
        [*_sign_warnings(value), _PILOT, INFLATED_SOURCE],
        {
            "sd_upper_limit": upper.value,
            "d_with_point_sd": raw_difference / sd,
            "inflation_factor": upper.details["inflation_factor"],
        },
    )


def _solve_delta(df: float, t_obs: float, probability: float) -> float:
    """delta con P(T <= t_obs | delta) = probability (decrescente in delta)."""

    def cdf(delta: float) -> float:
        return dist.nct_cdf(df, delta, t_obs)

    low, high = t_obs - 10.0, t_obs + 10.0
    steps = 0
    while cdf(low) < probability:
        low -= 10.0
        steps += 1
        if steps > 100:
            raise PowerComputationError("intervallo di d non convergente")
    while cdf(high) > probability:
        high += 10.0
        steps += 1
        if steps > 100:
            raise PowerComputationError("intervallo di d non convergente")
    for _ in range(200):
        mid = 0.5 * (low + high)
        if cdf(mid) > probability:
            low = mid
        else:
            high = mid
        if high - low <= 1e-10 * max(1.0, abs(mid)):
            break
    return 0.5 * (low + high)


def d_confidence_interval(
    d: float, n1: int, n2: int | None = None, confidence: float = 0.95
) -> EffectSizeResult:
    """Intervallo di confidenza bilaterale di d invertendo la t noncentrale.

    ``value`` e il limite inferiore (opzione conservativa per la
    pianificazione); il superiore e in ``details``. Con ``n2 = None`` il disegno
    e a un campione / appaiato (dz, df = n - 1).
    """

    _count(n1, "n1")
    if not 0.5 <= confidence < 1.0:
        raise PowerComputationError("confidence deve stare in [0.5, 1)")
    if n2 is None:
        scale = math.sqrt(1.0 / n1)
        df = float(n1 - 1)
        effect_scale = "dz"
    else:
        _count(n2, "n2")
        scale = math.sqrt(1.0 / n1 + 1.0 / n2)
        df = float(n1 + n2 - 2)
        effect_scale = "d"
    t_obs = d / scale
    tail = (1.0 - confidence) / 2.0
    lower = _solve_delta(df, t_obs, 1.0 - tail) * scale
    upper = _solve_delta(df, t_obs, tail) * scale
    warnings: list[BilingualText] = [_PILOT, INFLATED_SOURCE]
    if lower <= 0.0 <= upper:
        warnings.append(
            _t(
                "L'intervallo comprende 0: la stima non basta da sola per pianificare.",
                "The interval includes 0: the estimate alone is not enough to plan.",
            )
        )
    return _result(
        lower,
        effect_scale,
        "D_CI_NONCENTRAL_T_INVERSION",
        "limiti: delta con P(T <= t_obs | delta) = 1 - a/2 e a/2; d = delta * sqrt(1/n1 + 1/n2)",
        _t(
            f"Limite inferiore dell'intervallo di confidenza {confidence:.0%} di d",
            f"Lower limit of the {confidence:.0%} confidence interval for d",
        ),
        warnings,
        {"lower": lower, "upper": upper, "point": d, "df": df},
    )


# ---------------- Dispatcher per API e CLI ----------------


class EffectSizeKind(StrEnum):
    """Convertitore richiesto."""

    D_FROM_MEANS = "d_from_means"
    HEDGES_G = "hedges_g"
    D_FROM_T = "d_from_t"
    DZ_FROM_PAIRED_T = "dz_from_paired_t"
    DZ_FROM_DIFFERENCES = "dz_from_differences"
    DZ_FROM_D_AND_R = "dz_from_d_and_r"
    F_FROM_MEANS = "f_from_means"
    F_FROM_ETA2 = "f_from_eta2"
    F_FROM_PARTIAL_ETA2 = "f_from_partial_eta2"
    F2_FROM_R2 = "f2_from_r2"
    F2_FROM_R2_CHANGE = "f2_from_r2_change"
    W_FROM_PROPORTIONS = "w_from_proportions"
    W_FROM_TABLE = "w_from_table"
    D_FROM_R = "d_from_r"
    R_FROM_D = "r_from_d"
    PILOT_SD_UPPER = "pilot_sd_upper"
    PILOT_CONSERVATIVE_D = "pilot_conservative_d"
    D_CONFIDENCE_LOWER = "d_confidence_lower"


class EffectSizeRequest(FrozenModel):
    """Richiesta tipizzata per il dispatcher; i campi richiesti dipendono da ``kind``."""

    kind: EffectSizeKind
    mean1: float | None = None
    mean2: float | None = None
    sd1: float | None = None
    sd2: float | None = None
    sd: float | None = None
    n1: int | None = Field(default=None, ge=1, le=10_000_000)
    n2: int | None = Field(default=None, ge=1, le=10_000_000)
    n: int | None = Field(default=None, ge=1, le=10_000_000)
    t: float | None = None
    d: float | None = None
    r: float | None = None
    mean_difference: float | None = None
    sd_difference: float | None = None
    raw_difference: float | None = None
    means: tuple[float, ...] | None = Field(default=None, max_length=1000)
    ns: tuple[int, ...] | None = Field(default=None, max_length=1000)
    eta_squared: float | None = None
    r_squared: float | None = None
    r_squared_full: float | None = None
    r_squared_reduced: float | None = None
    expected: tuple[float, ...] | None = Field(default=None, max_length=1000)
    null: tuple[float, ...] | None = Field(default=None, max_length=1000)
    table: tuple[tuple[float, ...], ...] | None = Field(default=None, max_length=100)
    confidence: float | None = Field(default=None, ge=0.5, lt=1)


def _req[T](value: T | None, name: str) -> T:
    if value is None:
        raise PowerComputationError(f"campo richiesto mancante: {name}")
    return value


def compute_effect_size(request: EffectSizeRequest) -> EffectSizeResult:
    """Esegue il convertitore indicato da ``kind``; errori come PowerComputationError."""

    kind = request.kind
    q = request
    if kind is EffectSizeKind.D_FROM_MEANS:
        return d_from_means(
            _req(q.mean1, "mean1"),
            _req(q.mean2, "mean2"),
            _req(q.sd1, "sd1"),
            _req(q.sd2, "sd2"),
            _req(q.n1, "n1"),
            _req(q.n2, "n2"),
        )
    if kind is EffectSizeKind.HEDGES_G:
        return hedges_g(_req(q.d, "d"), _req(q.n1, "n1"), _req(q.n2, "n2"))
    if kind is EffectSizeKind.D_FROM_T:
        return d_from_t(_req(q.t, "t"), _req(q.n1, "n1"), _req(q.n2, "n2"))
    if kind is EffectSizeKind.DZ_FROM_PAIRED_T:
        return dz_from_paired_t(_req(q.t, "t"), _req(q.n, "n"))
    if kind is EffectSizeKind.DZ_FROM_DIFFERENCES:
        return dz_from_differences(
            _req(q.mean_difference, "mean_difference"), _req(q.sd_difference, "sd_difference")
        )
    if kind is EffectSizeKind.DZ_FROM_D_AND_R:
        return dz_from_d_and_correlation(_req(q.d, "d"), _req(q.r, "r"))
    if kind is EffectSizeKind.F_FROM_MEANS:
        return f_from_means(_req(q.means, "means"), _req(q.sd, "sd"), q.ns)
    if kind is EffectSizeKind.F_FROM_ETA2:
        return f_from_eta_squared(_req(q.eta_squared, "eta_squared"))
    if kind is EffectSizeKind.F_FROM_PARTIAL_ETA2:
        return f_from_eta_squared(_req(q.eta_squared, "eta_squared"), partial=True)
    if kind is EffectSizeKind.F2_FROM_R2:
        return f2_from_r_squared(_req(q.r_squared, "r_squared"))
    if kind is EffectSizeKind.F2_FROM_R2_CHANGE:
        return f2_from_r_squared_change(
            _req(q.r_squared_full, "r_squared_full"),
            _req(q.r_squared_reduced, "r_squared_reduced"),
        )
    if kind is EffectSizeKind.W_FROM_PROPORTIONS:
        return w_from_proportions(_req(q.expected, "expected"), _req(q.null, "null"))
    if kind is EffectSizeKind.W_FROM_TABLE:
        return w_from_table(_req(q.table, "table"))
    if kind is EffectSizeKind.D_FROM_R:
        return d_from_r(_req(q.r, "r"), q.n1, q.n2)
    if kind is EffectSizeKind.R_FROM_D:
        return r_from_d(_req(q.d, "d"), q.n1, q.n2)
    if kind is EffectSizeKind.PILOT_SD_UPPER:
        return pilot_sd_upper_limit(_req(q.sd, "sd"), _req(q.n, "n"), q.confidence or 0.8)
    if kind is EffectSizeKind.PILOT_CONSERVATIVE_D:
        return pilot_conservative_d(
            _req(q.raw_difference, "raw_difference"),
            _req(q.sd, "sd"),
            _req(q.n, "n"),
            q.confidence or 0.8,
        )
    return d_confidence_interval(_req(q.d, "d"), _req(q.n1, "n1"), q.n2, q.confidence or 0.95)


__all__ = [
    "EffectSizeKind",
    "EffectSizeRequest",
    "EffectSizeResult",
    "compute_effect_size",
    "d_confidence_interval",
    "d_from_means",
    "d_from_r",
    "d_from_t",
    "dz_from_d_and_correlation",
    "dz_from_differences",
    "dz_from_paired_t",
    "f2_from_r_squared",
    "f2_from_r_squared_change",
    "f_from_eta_squared",
    "f_from_means",
    "hedges_correction",
    "hedges_g",
    "pilot_conservative_d",
    "pilot_sd_upper_limit",
    "pooled_sd",
    "r_from_d",
    "w_from_proportions",
    "w_from_table",
]
