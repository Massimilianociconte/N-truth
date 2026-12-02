"""Curve di potenza: griglie limitate e deterministiche, punti coerenti con post hoc."""

from __future__ import annotations

import pytest

from ntruth.power.calculator import PowerComputationError
from ntruth.power.curves import (
    MAX_CURVE_POINTS,
    CurveAxis,
    float_grid,
    integer_grid,
    power_curve_by_effect,
    power_curve_by_n,
)
from ntruth.power.modes import PowerDesign
from ntruth.power.schema import PowerFamily

T2 = PowerFamily.T_TWO_SAMPLE


def test_integer_grid_is_bounded_and_unique() -> None:
    assert integer_grid(5, 9, 25) == (5, 6, 7, 8, 9)
    grid = integer_grid(5, 1000, 10)
    assert grid[0] == 5 and grid[-1] == 1000
    assert len(grid) == 10 and len(set(grid)) == 10
    assert list(grid) == sorted(grid)


def test_grids_reject_invalid_ranges() -> None:
    with pytest.raises(PowerComputationError):
        integer_grid(10, 5, 5)
    with pytest.raises(PowerComputationError):
        integer_grid(1, 10, MAX_CURVE_POINTS + 1)
    with pytest.raises(PowerComputationError):
        float_grid(0.0, 1.0, 5)
    with pytest.raises(PowerComputationError):
        float_grid(0.5, 0.4, 5)


def test_curve_by_n_matches_post_hoc_reference() -> None:
    curve = power_curve_by_n(T2, PowerDesign(), effect=0.5, alpha=0.05, n_start=5, n_stop=40)
    assert curve.axis is CurveAxis.SAMPLE_SIZE
    assert curve.x_label == "n_per_group"
    powers = [point.power for point in curve.points]
    assert all(value is not None for value in powers)
    assert powers == sorted(powers)  # type: ignore[type-var]
    at_20 = next(point for point in curve.points if point.x == 20.0)
    assert at_20.n_per_group == (20, 20) and at_20.n_total == 40
    # scipy.stats.nct, d = 0.5, n = 20/20, both tails
    assert at_20.power == pytest.approx(0.33793902892504113, abs=1e-8)
    assert curve.strategy == "HANDOFF_ONLY"
    assert curve.scientific_validation_status == "not_performed"


def test_curve_is_deterministic() -> None:
    first = power_curve_by_n(T2, PowerDesign(), effect=0.4, alpha=0.05, n_start=3, n_stop=90)
    second = power_curve_by_n(T2, PowerDesign(), effect=0.4, alpha=0.05, n_start=3, n_stop=90)
    assert first == second
    assert len(first.points) == 25


def test_curve_by_effect_and_out_of_domain_points() -> None:
    curve = power_curve_by_effect(
        PowerFamily.CORRELATION,
        PowerDesign(),
        alpha=0.05,
        n_total=30,
        effect_start=0.5,
        effect_stop=1.4,
        points=4,
    )
    assert curve.axis is CurveAxis.EFFECT
    values = [point.power for point in curve.points]
    assert values[0] is not None and values[1] is not None
    assert values[2] is None and values[3] is None  # rho beyond the supported range
    assert all(point.n_total == 30 for point in curve.points)


def test_curve_for_total_family_uses_total_n() -> None:
    curve = power_curve_by_n(
        PowerFamily.REGRESSION_OMNIBUS,
        PowerDesign(n_predictors_p=3),
        effect=0.15,
        alpha=0.05,
        n_start=10,
        n_stop=100,
        points=5,
    )
    assert curve.x_label == "n_total"
    assert [point.n_total for point in curve.points] == [int(point.x) for point in curve.points]


def test_k_group_curve() -> None:
    curve = power_curve_by_n(
        PowerFamily.ANOVA_ONEWAY,
        PowerDesign(n_groups_k=3),
        effect=0.25,
        alpha=0.05,
        n_start=20,
        n_stop=20,
        points=2,
    )
    point = curve.points[0]
    assert point.n_per_group == (20, 20, 20)
    # scipy.stats.ncf, lambda = f^2 N = 3.75, df = (2, 57)
    assert point.power == pytest.approx(0.3744310762563546, abs=1e-8)
