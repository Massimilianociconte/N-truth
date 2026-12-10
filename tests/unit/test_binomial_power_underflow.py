"""Controlli sui cutoff e sulla potenza esatta della binomiale centrale."""

from __future__ import annotations

import math

from ntruth.power import calculator as calc


def test_exact_power_when_both_seeds_underflow() -> None:
    result = calc.power_binomial_exact(1100, 0.5, 0.55, 0.05, two_sided=True)
    # P(X <= 517) + P(X >= 583), da pbinom(517, 1100, p) +
    # pbinom(582, 1100, p, lower.tail=FALSE), con p=0.5 e p=0.55.
    assert result.critical_value == 583
    assert result.actual_alpha is not None
    assert math.isclose(result.actual_alpha, 0.04996705194625177, rel_tol=1e-12)
    assert math.isclose(result.power, 0.9135369328670327, rel_tol=1e-12)


def test_one_sided_power_reflects_successes_and_failures() -> None:
    # N=460: seme sotto H0 subnormale ma non nullo; N=500: seme nullo.
    for n in (460, 500):
        upper = calc.power_binomial_exact(n, 0.8, 0.82, 0.05, two_sided=False)
        lower = calc.power_binomial_exact(n, 0.2, 0.18, 0.05, two_sided=False)
        assert upper.critical_value == n - lower.critical_value
        assert upper.actual_alpha is not None and lower.actual_alpha is not None
        assert math.isclose(upper.actual_alpha, lower.actual_alpha, rel_tol=1e-12)
        assert 0 < upper.power < 1
        assert math.isclose(upper.power, lower.power, rel_tol=1e-12)


def test_solver_finds_first_sufficient_n_with_extreme_baseline() -> None:
    # Enumerazione indipendente della binomiale: primo N utile 375 (code <=325, >=349).
    result = calc.solve_n_binomial_exact(0.9, 0.94, 0.05, 0.8, two_sided=True)
    assert result.n_total == 375
    assert result.critical_value == 349
    assert math.isclose(result.achieved_power, 0.8101184745999812, rel_tol=1e-12)


def test_equal_tail_cutoff_includes_exact_boundary() -> None:
    # Per Bin(8, 1/2), P(X <= 1) = P(X >= 7) = 9/256 esattamente.
    alpha = 18 / 256
    result = calc.power_binomial_exact(8, 0.5, 0.75, alpha, two_sided=True)
    expected_power = sum(math.comb(8, k) * 3**k for k in (0, 1, 7, 8)) / 4**8
    assert result.critical_value == 7
    assert result.actual_alpha == alpha
    assert math.isclose(result.power, expected_power, rel_tol=1e-14)
