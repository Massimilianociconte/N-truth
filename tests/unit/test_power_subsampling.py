"""Unita o osservazioni per unita: piano di sottocampionamento.

Riferimenti calcolati con scipy (t noncentrale, ricerca intera indipendente) e
confermati da Monte Carlo a 40k repliche per (k, m) = (13, 10), (36, 2), (8, 100).
"""

from __future__ import annotations

import math

import pytest

from ntruth.power.calculator import PowerComputationError
from ntruth.power.schema import SubsamplingInput
from ntruth.power.subsampling import plan_subsampling, subsampling_plan, unit_level_effect

# m -> (unita per gruppo, potenza raggiunta) per d = 0.5, ICC = 0.1, alpha 0.05, potenza 0.8
REFERENCE = {
    1: (64, 0.8014595579),
    2: (36, 0.8053750870),
    3: (27, 0.8134667714),
    5: (19, 0.8089322801),
    10: (13, 0.8011657851),
    20: (11, 0.8336557654),
    50: (9, 0.8259011846),
    100: (8, 0.8040278005),
}


def test_units_per_group_match_independent_reference() -> None:
    plan = plan_subsampling(effect_size_d=0.5, icc=0.1, alpha=0.05, target_power=0.8)
    observed = {row.obs_per_unit: (row.units_per_group, row.achieved_power) for row in plan.options}
    for m, (units, power) in REFERENCE.items():
        assert observed[m][0] == units, m
        assert observed[m][1] == pytest.approx(power, abs=1e-6), m
    # Nessun numero di osservazioni porta sotto 8 unita per gruppo.
    assert plan.units_floor_per_group == 8
    assert min(row.units_per_group for row in plan.options) >= plan.units_floor_per_group


def test_cost_optimum_and_cheapest_option() -> None:
    plan = plan_subsampling(
        effect_size_d=0.5,
        icc=0.1,
        alpha=0.05,
        target_power=0.8,
        cost_per_unit=100,
        cost_per_observation=2,
    )
    assert plan.cost_optimal_obs_per_unit == pytest.approx(math.sqrt(50 * 0.9 / 0.1))
    assert plan.cheapest is not None and plan.cheapest.obs_per_unit == 20
    assert plan.cheapest.total_cost == 2 * 11 * (100 + 20 * 2)


def test_extreme_icc_values() -> None:
    no_clustering = plan_subsampling(effect_size_d=0.5, icc=0.0, alpha=0.05, target_power=0.8)
    assert no_clustering.units_floor_per_group is None
    # Con ICC = 0 ogni osservazione vale un'unita: k*m resta circa costante.
    assert unit_level_effect(0.5, 0.0, 4) == pytest.approx(1.0)
    all_between = plan_subsampling(effect_size_d=0.5, icc=1.0, alpha=0.05, target_power=0.8)
    assert {row.units_per_group for row in all_between.options} == {64}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"effect_size_d": 0.0, "icc": 0.1},
        {"effect_size_d": 0.5, "icc": 1.5},
        {"effect_size_d": 0.5, "icc": 0.1, "obs_per_unit_options": (0,)},
        {"effect_size_d": 0.5, "icc": 0.1, "cost_per_unit": 10.0},
    ],
)
def test_invalid_inputs_fail_closed(kwargs: dict) -> None:
    with pytest.raises(PowerComputationError):
        plan_subsampling(alpha=0.05, target_power=0.8, **kwargs)


def test_typed_plan_declares_model_and_floor() -> None:
    result = subsampling_plan(SubsamplingInput(effect_size_d=0.5, icc=0.1))
    assert result.method == "UNIT_MEAN_T_TWO_SAMPLE_RANDOM_INTERCEPT"
    assert result.units_floor_per_group == 8
    assert any("pavimento" in caveat for caveat in result.caveats)


def test_costs_must_be_declared_together() -> None:
    with pytest.raises(ValueError, match="insieme"):
        SubsamplingInput(effect_size_d=0.5, icc=0.1, cost_per_unit=10)


def test_cli_shows_floor_and_cheapest_option() -> None:
    from typer.testing import CliRunner

    from ntruth.cli.main import app

    result = CliRunner().invoke(
        app,
        [
            "power",
            "subsampling",
            "--d",
            "0.5",
            "--icc",
            "0.1",
            "--cost-unit",
            "100",
            "--cost-obs",
            "2",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "almeno 8 unita per gruppo" in result.output
    assert "<- costo minimo" in result.output
