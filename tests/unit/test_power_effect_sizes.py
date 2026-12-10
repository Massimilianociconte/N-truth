"""Effect size: valore, nome della formula (IT/EN) e avvisi.

Riferimenti da ``scripts/verify_power_reference.py`` (numpy 2.4.6 / scipy 1.18.1);
il metodo e indicato accanto a ogni costante.
"""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from ntruth.power import effect_sizes as es
from ntruth.power.calculator import PowerComputationError
from ntruth.power.messages import INFLATED_SOURCE

CASES = [
    # (callable, expected, method)
    (lambda: es.d_from_means(10, 8, 2.0, 2.5, 8, 8), 0.8834522085987723),  # numpy pooled SD
    (lambda: es.hedges_g(0.8, 10, 12), 0.7695556269925982),  # exact J, scipy.special.gammaln
    (lambda: es.d_from_t(2.5, 12, 14), 0.983494740586804),  # t sqrt(1/n1 + 1/n2)
    (lambda: es.dz_from_paired_t(3.1, 15), 0.8004165582161995),  # t / sqrt(n)
    (lambda: es.dz_from_d_and_correlation(0.5, 0.6), 0.5590169943749475),  # d / sqrt(2(1-r))
    (lambda: es.f_from_means([10.0, 12.0, 14.0], 4.0), 0.408248290463863),  # numpy std / sd
    # numpy weighted SD of means / sd
    (lambda: es.f_from_means([10.0, 12.0, 14.0], 4.0, [5, 10, 15]), 0.37267799624996495),
    (lambda: es.f_from_eta_squared(0.06), 0.25264557631995566),  # sqrt(eta2 / (1 - eta2))
    (lambda: es.f2_from_r_squared(0.2), 0.25),  # R2 / (1 - R2)
    (lambda: es.f2_from_r_squared_change(0.3, 0.2), 0.14285714285714288),
    # sqrt(scipy.stats.chisquare / N), N = 1000
    (lambda: es.w_from_proportions([0.4, 0.35, 0.25], [1 / 3, 1 / 3, 1 / 3]), 0.18708286933869708),
    # sqrt(scipy.stats.chi2_contingency(correction=False) / N), N = 1000
    (lambda: es.w_from_table([[0.30, 0.20], [0.15, 0.35]]), 0.30151134457776363),
    (lambda: es.d_from_r(0.3), 0.628970902033151),  # 2 r / sqrt(1 - r^2)
    (lambda: es.r_from_d(0.5, 10, 30), 0.2116036847575795),  # d / sqrt(d^2 + a)
    (lambda: es.pilot_sd_upper_limit(2.0, 12, 0.8), 2.509163504643916),  # scipy.stats.chi2.ppf
    (lambda: es.pilot_conservative_d(1.5, 2.0, 12, 0.8), 0.5978087905486534),  # diff / UCL
    # lower limit by scipy.stats.nct inversion + brentq
    (lambda: es.d_confidence_interval(0.8, 10, 10, 0.95), -0.12427405842421457),
]


@pytest.mark.parametrize(("make", "expected"), CASES)
def test_helper_values_and_contract(make, expected: float) -> None:
    result = make()
    assert result.value == pytest.approx(expected, abs=1e-9)
    assert result.planning_value == pytest.approx(abs(expected), abs=1e-9)
    assert result.formula_name.it and result.formula_name.en
    assert result.formula
    # publication-bias warning always present
    assert INFLATED_SOURCE in result.warnings


def test_dz_from_differences() -> None:
    # dz = mean / sd of the differences (exact arithmetic; the reference script checks it
    # against numpy on 50 simulated differences)
    result = es.dz_from_differences(1.0, 2.0)
    assert result.value == pytest.approx(0.5)
    assert result.scale == "dz"


def test_d_confidence_interval_upper_limit() -> None:
    # scipy.stats.nct inversion + brentq, d = 0.8, n = 10/10, 95%
    result = es.d_confidence_interval(0.8, 10, 10, 0.95)
    assert result.details["upper"] == pytest.approx(1.7039595708763553, abs=1e-7)
    assert any("0" in w.en and "interval" in w.en for w in result.warnings)


def test_hedges_correction_is_exact_not_the_approximation() -> None:
    result = es.hedges_g(0.8, 10, 12)
    assert result.details["j_approx"] == pytest.approx(1.0 - 3.0 / (4.0 * 20 - 1.0))
    assert result.value != pytest.approx(0.8 * result.details["j_approx"], abs=1e-9)


def test_negative_effect_keeps_sign_and_warns() -> None:
    result = es.d_from_means(8, 10, 2.0, 2.0, 30, 30)
    assert result.value < 0
    assert result.planning_value == pytest.approx(-result.value)
    assert any("Negative" in w.en for w in result.warnings)


def test_partial_eta_squared_flags_the_convention() -> None:
    plain = es.f_from_eta_squared(0.1)
    partial = es.f_from_eta_squared(0.1, partial=True)
    assert plain.value == pytest.approx(partial.value)
    assert len(partial.warnings) == len(plain.warnings) + 1


def test_r_d_roundtrip() -> None:
    d = es.d_from_r(0.4, 12, 20).value
    assert es.r_from_d(d, 12, 20).value == pytest.approx(0.4)
    assert es.r_from_d(es.d_from_r(-0.25).value).value == pytest.approx(-0.25)


def test_pilot_upper_limit_inflates_sd() -> None:
    result = es.pilot_sd_upper_limit(2.0, 12, 0.8)
    assert result.value > 2.0
    assert result.details["inflation_factor"] == pytest.approx(result.value / 2.0)
    assert result.method == "PILOT_SD_UPPER_CONFIDENCE_LIMIT"


@pytest.mark.parametrize(
    "make",
    [
        lambda: es.d_from_means(1, 2, 0.0, 1.0, 5, 5),
        lambda: es.f_from_eta_squared(1.0),
        lambda: es.d_from_r(1.0),
        lambda: es.dz_from_d_and_correlation(0.5, 1.0),
        lambda: es.w_from_proportions([0.5, 0.6], [0.5, 0.5]),
        lambda: es.w_from_table([[1.0, 0.0], [0.0, 0.0]]),
        lambda: es.pilot_sd_upper_limit(1.0, 1),
        lambda: es.f2_from_r_squared_change(0.2, 0.3),
    ],
)
def test_invalid_inputs_fail_closed(make) -> None:
    with pytest.raises(PowerComputationError):
        make()


def test_dispatcher_covers_every_kind() -> None:
    requests = {
        es.EffectSizeKind.D_FROM_MEANS: {
            "mean1": 10,
            "mean2": 8,
            "sd1": 2,
            "sd2": 2.5,
            "n1": 8,
            "n2": 8,
        },
        es.EffectSizeKind.HEDGES_G: {"d": 0.8, "n1": 10, "n2": 12},
        es.EffectSizeKind.D_FROM_T: {"t": 2.5, "n1": 12, "n2": 14},
        es.EffectSizeKind.DZ_FROM_PAIRED_T: {"t": 3.1, "n": 15},
        es.EffectSizeKind.DZ_FROM_DIFFERENCES: {"mean_difference": 1.0, "sd_difference": 2.0},
        es.EffectSizeKind.DZ_FROM_D_AND_R: {"d": 0.5, "r": 0.6},
        es.EffectSizeKind.F_FROM_MEANS: {"means": [10, 12, 14], "sd": 4},
        es.EffectSizeKind.F_FROM_ETA2: {"eta_squared": 0.06},
        es.EffectSizeKind.F_FROM_PARTIAL_ETA2: {"eta_squared": 0.06},
        es.EffectSizeKind.F2_FROM_R2: {"r_squared": 0.2},
        es.EffectSizeKind.F2_FROM_R2_CHANGE: {"r_squared_full": 0.3, "r_squared_reduced": 0.2},
        es.EffectSizeKind.W_FROM_PROPORTIONS: {"expected": [0.4, 0.6], "null": [0.5, 0.5]},
        es.EffectSizeKind.W_FROM_TABLE: {"table": [[30, 20], [15, 35]]},
        es.EffectSizeKind.D_FROM_R: {"r": 0.3},
        es.EffectSizeKind.R_FROM_D: {"d": 0.5},
        es.EffectSizeKind.PILOT_SD_UPPER: {"sd": 2.0, "n": 12},
        es.EffectSizeKind.PILOT_CONSERVATIVE_D: {"raw_difference": 1.5, "sd": 2.0, "n": 12},
        es.EffectSizeKind.D_CONFIDENCE_LOWER: {"d": 0.8, "n1": 10, "n2": 10},
    }
    assert set(requests) == set(es.EffectSizeKind)
    for kind, fields in requests.items():
        result = es.compute_effect_size(es.EffectSizeRequest(kind=kind, **fields))
        assert math.isfinite(result.value), kind
    # counts are normalised: same w as the proportion table (scipy reference above)
    counts = es.compute_effect_size(
        es.EffectSizeRequest(kind=es.EffectSizeKind.W_FROM_TABLE, table=((30, 20), (15, 35)))
    )
    assert counts.value == pytest.approx(0.30151134457776363, abs=1e-12)


def test_dispatcher_reports_missing_fields() -> None:
    with pytest.raises(PowerComputationError):
        es.compute_effect_size(es.EffectSizeRequest(kind=es.EffectSizeKind.D_FROM_T, t=2.0))
    with pytest.raises(ValidationError):
        es.EffectSizeRequest(kind="d_from_t", t=2.0, unexpected=1)  # type: ignore[call-arg]
