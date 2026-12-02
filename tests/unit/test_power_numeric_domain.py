"""Dominio numerico del power planner: errori di input, mai errori interni.

Un fuzz degli endpoint (revisione 2026-09-26) ha trovato input validi per lo
schema che producevano un errore 500 o bloccavano il server per minuti: alpha
sotto la precisione della doppia precisione, potenza calcolata pari a 1.0,
overflow nella sensitivity sui rapporti, elenchi per gruppo oltre la lunghezza
del testo, effetti e disegni fuori da ogni plausibilita. Ognuno ora e un errore
di validazione o un ``PowerComputationError`` (fail-closed).
"""

from __future__ import annotations

import time

import pytest
from pydantic import ValidationError
from test_power_planner import _base, _sesoi

from ntruth.power import calculator as calc
from ntruth.power import distributions as dist
from ntruth.power.calculator import MIN_SUPPORTED_ALPHA, PowerComputationError
from ntruth.power.planner import _per_group_text, _scale_effect, build_power_plan
from ntruth.power.schema import PowerFamily, SubsamplingInput
from ntruth.power.subsampling import subsampling_plan


@pytest.mark.parametrize("alpha", [5e-324, 1e-300, 1e-12, MIN_SUPPORTED_ALPHA / 2])
def test_alpha_below_the_numeric_floor_is_rejected(alpha: float) -> None:
    with pytest.raises(PowerComputationError, match="minimo supportato"):
        calc.solve_n_t_two_sample(0.5, alpha, 0.8, True)


def test_alpha_at_the_floor_is_still_computed() -> None:
    result = calc.solve_n_t_two_sample(0.5, MIN_SUPPORTED_ALPHA, 0.8, True)
    assert result.achieved_power >= 0.8


def test_distribution_domain_errors_are_power_computation_errors() -> None:
    # Sottoclasse di ValueError: i chiamanti esistenti restano compatibili.
    with pytest.raises(PowerComputationError):
        dist.t_ppf(10.0, 1.0)
    with pytest.raises(ValueError):
        dist.nct_cdf(-1.0, 1.0, 1.0)


def test_power_rounded_to_one_is_reported_not_rejected() -> None:
    result = subsampling_plan(
        SubsamplingInput(effect_size_d=10.0, icc=0.5, alpha=0.5, target_power=0.5)
    )
    assert all(0.0 < row.achieved_power <= 1.0 for row in result.rows)


def test_ratio_sensitivity_overflow_is_skipped() -> None:
    assert _scale_effect(PowerFamily.LOGISTIC_WALD, 1e300, 10.0) is None
    assert _scale_effect(PowerFamily.LOGISTIC_WALD, 2.0, 2.0) == pytest.approx(4.0)


def test_many_groups_are_summarised_in_the_statement() -> None:
    assert _per_group_text((5, 5)) == "5, 5"
    assert _per_group_text(tuple(range(3, 1003))) == "3-1002 in 1000 gruppi"
    plan = build_power_plan(
        _base(
            family=PowerFamily.ANOVA_ONEWAY,
            cohen_d=None,
            cohen_f=0.4,
            n_groups_k=40,
            sesoi=_sesoi(0.4, "f"),
        )
    )
    assert "in 40 gruppi" in plan.eu_statement


@pytest.mark.parametrize(
    "overrides",
    [
        {"cohen_d": 5282.0},
        {"allocation_ratio": 7744.0},
        {"n_groups_k": 4027},
        {"multiplicity_m": 10**9},
        {"sensitivity_multipliers": tuple([1.0] * 100)},
        {"sensitivity_multipliers": (0.5, 1e6)},
    ],
    ids=["effect", "ratio", "groups", "multiplicity", "many-multipliers", "huge-multiplier"],
)
def test_implausible_designs_are_validation_errors(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _base(**overrides)


def test_million_unit_plans_are_solved_quickly() -> None:
    started = time.perf_counter()
    result = calc.solve_n_t_two_sample(0.01, 0.002, 0.999999, True)
    assert result.n_per_group[0] > 1_000_000
    assert time.perf_counter() - started < 5.0


def test_quantile_cache_is_bounded() -> None:
    for df in range(1, dist._CHI2_QUANTILE_CACHE_MAX + 50):
        dist._chi2_midpoint_quantiles(4e5 + df, 32)
    assert len(dist._CHI2_QUANTILE_CACHE) <= dist._CHI2_QUANTILE_CACHE_MAX


@pytest.mark.parametrize(
    ("df", "p", "expected"),
    [
        # Valori di riferimento scipy.stats.chi2.ppf (1.18).
        (1.0, 1e-10, 1.570796326794896e-20),
        (1.0, 1e-5, 1.5707963268771464e-10),
        (2.0, 1e-10, 2.0000000000999938e-10),
    ],
)
def test_chi2_lower_tail_quantiles_terminate_and_are_accurate(
    df: float, p: float, expected: float
) -> None:
    # Prima il ciclo sul limite inferiore non terminava (df = 1, p = 1e-10) e la
    # tolleranza assoluta dava errori relativi del 0.3% sui quantili piccoli.
    started = time.perf_counter()
    assert dist.chi2_ppf(df, p) == pytest.approx(expected, rel=1e-6)
    assert time.perf_counter() - started < 1.0
