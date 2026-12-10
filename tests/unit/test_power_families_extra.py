"""Famiglie aggiunte (correlazione, ANCOVA, RM-ANOVA, rank A.R.E., log-rank).

I valori di riferimento vengono da ``scripts/verify_power_reference.py``
(seed 20261202, scipy 1.18.1 / numpy 2.4.6), mai da memoria. Per ogni costante
il commento indica il metodo. Le righe Monte Carlo usano 20000 repliche: la
tolleranza e 3 MCSE; dove il metodo e un'approssimazione documentata lo scarto
misurato e fissato come limite superiore e il segno (ottimistico/prudente) e
verificato.
"""

from __future__ import annotations

import math

import pytest

from ntruth.power import families_extra as fx
from ntruth.power.calculator import PowerComputationError


def _within_mcse(value: float, reference: float, mcse: float) -> None:
    assert abs(value - reference) <= 3.0 * mcse, (value, reference, mcse)


# ---------------- Correlazione ----------------

# quad della densita di Hotelling di r (scipy.special.hyp2f1 + scipy.integrate.quad)
R_CDF_REFERENCE = [
    (10, 0.3, 0.1, 0.265807395597433),
    (12, 0.6, 0.5, 0.2939540320391624),
    (30, -0.5, -0.2, 0.9678608514501654),
    (100, 0.95, 0.94, 0.16476378245064346),
    (3, 0.8, 0.0, 0.09999999999999994),
    (50, 0.0, 0.25, 0.9600251278164342),
]


@pytest.mark.parametrize(("n", "rho", "c", "reference"), R_CDF_REFERENCE)
def test_r_cdf_matches_hotelling_density(n: int, rho: float, c: float, reference: float) -> None:
    assert fx.r_cdf(c, rho, n) == pytest.approx(reference, abs=1e-9)


def test_r_cdf_symmetry_and_ppf_roundtrip() -> None:
    assert fx.r_cdf(-0.3, 0.4, 20) == pytest.approx(1.0 - fx.r_cdf(0.3, -0.4, 20), abs=1e-12)
    for p in (0.025, 0.5, 0.975):
        assert fx.r_cdf(fx.r_ppf(p, 0.35, 25), 0.35, 25) == pytest.approx(p, abs=1e-9)


# critical r by brentq on the Hotelling CDF, power = tail areas under rho1 (scipy)
CORRELATION_POWER_REFERENCE = [
    (84, 0.3, 0.0, 0.05, True, 0.8003389534273228),
    (90, 0.5, 0.2, 0.05, True, 0.9014605745893549),
    (30, -0.4, 0.0, 0.05, False, 0.7262704896005778),
    (12, 0.6, 0.0, 0.05, True, 0.5830485809110817),
    (50, 0.3, 0.6, 0.01, False, 0.6263744975925074),
]


@pytest.mark.parametrize(
    ("n", "rho1", "rho0", "alpha", "two_sided", "reference"), CORRELATION_POWER_REFERENCE
)
def test_exact_correlation_power(
    n: int, rho1: float, rho0: float, alpha: float, two_sided: bool, reference: float
) -> None:
    result = fx.power_correlation(n, rho1, alpha, two_sided, rho0)
    assert result.power == pytest.approx(reference, abs=1e-7)
    assert result.df == (float(n - 2),)


@pytest.mark.parametrize(
    ("rho1", "rho0", "target", "expected_n"),
    # reference power(N-1) < target <= power(N), Hotelling density (scipy)
    [(0.3, 0.0, 0.8, 84), (0.5, 0.2, 0.9, 90), (0.1, 0.0, 0.8, 782)],
)
def test_exact_correlation_sample_size(
    rho1: float, rho0: float, target: float, expected_n: int
) -> None:
    solved = fx.solve_n_correlation(rho1, 0.05, target, True, rho0)
    assert solved.n_total == expected_n
    assert solved.achieved_power >= target


def test_exact_correlation_matches_pearson_test_monte_carlo() -> None:
    # Monte Carlo 20000 reps, seed 20261202, Pearson t test: 0.8016, MCSE 0.00282
    _within_mcse(fx.power_correlation(84, 0.3, 0.05, True).power, 0.8016, 0.00282)
    # Monte Carlo 20000 reps, critical r from the Hotelling density, rho0 = 0.2: 0.8996, MCSE 0.00213
    _within_mcse(fx.power_correlation(90, 0.5, 0.05, True, 0.2).power, 0.8996, 0.00213)


def test_fisher_z_is_a_named_approximation() -> None:
    fisher = fx.CorrelationMethod.FISHER_Z
    # Monte Carlo 20000 reps, Fisher z test: 0.80795 (MCSE 0.00279) and 0.5751 (MCSE 0.0035).
    # Approximation without bias correction: slightly conservative, gaps -0.0076 and -0.0162.
    assert fx.power_correlation(85, 0.3, 0.05, True, 0.0, fisher).power == pytest.approx(
        0.80795, abs=0.01
    )
    small = fx.power_correlation(40, 0.5, 0.05, True, 0.2, fisher).power
    assert 0.5751 - 0.02 < small < 0.5751
    # verify_power_reference a_priori, scipy.stats.norm with arctanh:
    # power(84) = 0.79552 < 0.8 <= power(85) = 0.80035
    assert fx.solve_n_correlation(0.3, 0.05, 0.8, True, method=fisher).n_total == 85


def test_correlation_rejects_invalid_inputs() -> None:
    with pytest.raises(PowerComputationError):
        fx.power_correlation(30, 0.3, 0.05, True, 0.3)
    with pytest.raises(PowerComputationError):
        fx.power_correlation(30, 1.0, 0.05, True)
    with pytest.raises(PowerComputationError):
        fx.power_correlation(2, 0.3, 0.05, True)


# ---------------- ANCOVA ----------------


@pytest.mark.parametrize(
    ("n_total", "k", "covariates", "f", "reference"),
    # scipy.stats.ncf, lambda = f^2 N, df = (k - 1, N - k - covariates)
    [
        (159, 3, 1, 0.25, 0.8048353058890051),
        (40, 2, 2, 0.4, 0.6921406179353088),
        (90, 3, 3, 0.35, 0.8398922796648741),
    ],
)
def test_ancova_power_formula(
    n_total: int, k: int, covariates: int, f: float, reference: float
) -> None:
    result = fx.power_ancova(n_total, k, covariates, f, 0.05)
    assert result.power == pytest.approx(reference, abs=1e-7)
    assert result.df == (float(k - 1), float(n_total - k - covariates))
    assert result.noncentrality == pytest.approx(f * f * n_total)


def test_ancova_sample_size_and_ols_monte_carlo() -> None:
    # scipy.stats.ncf: power(156) = 0.79668 < 0.8 <= power(159) = 0.80484
    solved = fx.solve_n_ancova(3, 1, 0.25, 0.05, 0.8)
    assert solved.n_total == 159
    assert solved.n_per_group == (53, 53, 53)
    # Monte Carlo 20000 reps, OLS F with random N(0,1) covariate: 0.8027, MCSE 0.00281
    _within_mcse(fx.power_ancova(159, 3, 1, 0.25, 0.05).power, 0.8027, 0.00281)
    # Monte Carlo 20000 reps, N=40, two random covariates: 0.6667, MCSE 0.00333. The
    # fixed-covariate formula is optimistic by 0.0254 at small N (documented caveat).
    small = fx.power_ancova(40, 2, 2, 0.4, 0.05).power
    assert 0.6667 < small < 0.6667 + 0.03


# ---------------- ANOVA a misure ripetute ----------------

W, B, X = fx.RmEffect.WITHIN, fx.RmEffect.BETWEEN, fx.RmEffect.INTERACTION


@pytest.mark.parametrize(
    ("effect", "n_total", "k", "m", "rho", "eps", "f", "reference"),
    # scipy.stats.ncf with the G*Power 3.1 default lambda and df
    [
        (W, 28, 1, 3, 0.5, 1.0, 0.25, 0.8124546105447642),
        (B, 86, 2, 3, 0.5, 1.0, 0.25, 0.8014718528749297),
        (X, 28, 2, 3, 0.5, 1.0, 0.25, 0.8115602176613854),
        (W, 30, 1, 4, 0.6, 0.7, 0.2, 0.7092833610136398),
        (X, 45, 3, 4, 0.3, 0.8, 0.2, 0.5597778134617147),
    ],
)
def test_rm_anova_power_formula(
    effect: fx.RmEffect,
    n_total: int,
    k: int,
    m: int,
    rho: float,
    eps: float,
    f: float,
    reference: float,
) -> None:
    result = fx.power_rm_anova(effect, n_total, k, m, rho, eps, f, 0.05)
    assert result.power == pytest.approx(reference, abs=1e-7)


@pytest.mark.parametrize(
    ("effect", "k", "expected_n"),
    # scipy.stats.ncf brackets: power(N - step) < 0.8 <= power(N)
    [(W, 1, 28), (B, 2, 86), (X, 2, 28)],
)
def test_rm_anova_sample_size(effect: fx.RmEffect, k: int, expected_n: int) -> None:
    solved = fx.solve_n_rm_anova(effect, k, 3, 0.5, 1.0, 0.25, 0.05, 0.8)
    assert solved.n_total == expected_n


def test_rm_anova_matches_classic_tests_under_compound_symmetry() -> None:
    # Monte Carlo 20000 reps, univariate RM F, compound symmetry: 0.81285, MCSE 0.00276
    _within_mcse(fx.power_rm_anova(W, 28, 1, 3, 0.5, 1.0, 0.25, 0.05).power, 0.81285, 0.00276)
    # Monte Carlo 20000 reps, between-subjects F on subject means: 0.79955, MCSE 0.00283
    _within_mcse(fx.power_rm_anova(B, 86, 2, 3, 0.5, 1.0, 0.25, 0.05).power, 0.79955, 0.00283)
    # Monte Carlo 20000 reps, group x time F: 0.80535, MCSE 0.0028
    _within_mcse(fx.power_rm_anova(X, 28, 2, 3, 0.5, 1.0, 0.25, 0.05).power, 0.80535, 0.0028)


def test_rm_anova_nonsphericity_formula_is_optimistic_against_gg_test() -> None:
    # Monte Carlo 20000 reps, AR(1) phi=0.7, m=4, GG-corrected test estimated from the data:
    # 0.74525 (MCSE 0.00308) at N=24, population eps 0.7689, mean rho 0.5705. The G*Power
    # formula gives 0.8014: optimistic by 0.056 (documented caveat).
    # population GG epsilon and mean correlation of AR(1) phi=0.7, m=4 (numpy, same script)
    rho_bar, eps = 0.5705, 0.7689023659544315
    solved = fx.solve_n_rm_anova(W, 1, 4, rho_bar, eps, 0.25, 0.05, 0.8)
    # verify_power_reference a_priori, scipy.stats.ncf with eps-scaled df and lambda:
    # power(23) = 0.78176 < 0.8 <= power(24) = 0.80138
    assert solved.n_total == 24
    power = fx.power_rm_anova(W, 24, 1, 4, rho_bar, eps, 0.25, 0.05).power
    assert 0.74525 < power < 0.74525 + 0.07


def test_rm_anova_rejects_out_of_range_structure() -> None:
    with pytest.raises(PowerComputationError):
        fx.power_rm_anova(W, 20, 1, 3, 0.5, 0.4, 0.25, 0.05)  # eps < 1/(m-1)
    with pytest.raises(PowerComputationError):
        fx.power_rm_anova(W, 20, 1, 3, -0.6, 1.0, 0.25, 0.05)  # rho <= -1/(m-1)
    with pytest.raises(PowerComputationError):
        fx.power_rm_anova(B, 20, 1, 3, 0.5, 1.0, 0.25, 0.05)  # between needs k >= 2


# ---------------- Test di rango (A.R.E.) ----------------


def test_are_constants() -> None:
    are = fx.ARE_BY_PARENT
    assert are[fx.ParentDistribution.NORMAL] == pytest.approx(3.0 / math.pi)
    assert are[fx.ParentDistribution.LOGISTIC] == pytest.approx(math.pi**2 / 9.0)
    assert are[fx.ParentDistribution.LAPLACE] == pytest.approx(1.5)
    assert are[fx.ParentDistribution.MIN_ARE] == pytest.approx(0.864)


def test_rank_sample_sizes() -> None:
    normal = 3.0 / math.pi
    # scipy.stats.nct with ARE*N units: power(66/66) = 0.79533 < 0.8 <= power(67/67) = 0.80134
    assert fx.solve_n_wilcoxon_mann_whitney(0.5, 0.05, 0.8, True, normal).n_total == 134
    # scipy.stats.nct with ARE*N units: power(34) = 0.78848 < 0.8 <= power(35) = 0.80069
    assert fx.solve_n_wilcoxon_signed_rank(0.5, 0.05, 0.8, True, normal).n_total == 35


@pytest.mark.parametrize(
    ("parent", "n", "d", "reference", "mcse"),
    # Monte Carlo 20000 reps, scipy.stats.mannwhitneyu (method auto), parents scaled to SD 1
    [
        ("NORMAL", 67, 0.5, 0.8038, 0.00281),
        ("MIN_ARE", 50, 0.6, 0.78575, 0.0029),
        ("NORMAL", 8, 1.2, 0.58665, 0.00348),
    ],
)
def test_wmw_matches_monte_carlo(
    parent: str, n: int, d: float, reference: float, mcse: float
) -> None:
    are = fx.ARE_BY_PARENT[fx.ParentDistribution(parent)]
    _within_mcse(fx.power_wilcoxon_mann_whitney(n, n, d, 0.05, True, are).power, reference, mcse)


def test_are_method_is_optimistic_with_heavy_tails() -> None:
    laplace = fx.ARE_BY_PARENT[fx.ParentDistribution.LAPLACE]
    logistic = fx.ARE_BY_PARENT[fx.ParentDistribution.LOGISTIC]
    # Monte Carlo 20000 reps, mannwhitneyu, Laplace n=30/group d=0.6: 0.7561 (gap +0.048)
    wmw = fx.power_wilcoxon_mann_whitney(30, 30, 0.6, 0.05, True, laplace).power
    assert 0.7561 < wmw < 0.7561 + 0.06
    # Monte Carlo 20000 reps, wilcoxon, Laplace n=25 dz=0.55: 0.833 (gap +0.073)
    sr = fx.power_wilcoxon_signed_rank(25, 0.55, 0.05, True, laplace).power
    assert 0.833 < sr < 0.833 + 0.085
    # Monte Carlo 20000 reps, mannwhitneyu, logistic n=40/group d=0.6: 0.78405 (gap +0.0094)
    logi = fx.power_wilcoxon_mann_whitney(40, 40, 0.6, 0.05, True, logistic).power
    assert logi == pytest.approx(0.78405, abs=0.015)


def test_signed_rank_matches_monte_carlo() -> None:
    normal = 3.0 / math.pi
    # Monte Carlo 20000 reps, scipy.stats.wilcoxon, normal n=35 dz=0.5: 0.7988, MCSE 0.00283
    _within_mcse(fx.power_wilcoxon_signed_rank(35, 0.5, 0.05, True, normal).power, 0.7988, 0.00283)
    # Monte Carlo 20000 reps, exact signed-rank, normal n=10 dz=1: 0.78855 (A.R.E. -0.0089)
    small = fx.power_wilcoxon_signed_rank(10, 1.0, 0.05, True, normal).power
    assert small == pytest.approx(0.78855, abs=0.015)


# ---------------- Log-rank (Schoenfeld) ----------------


def test_schoenfeld_events() -> None:
    # (z_{a/2} + z_b)^2 / (p1 p2 ln^2 HR) with scipy.stats.norm
    assert fx.schoenfeld_events(0.6, 0.05, 0.8, True) == pytest.approx(120.31570437749926)
    assert fx.schoenfeld_events(0.5, 0.05, 0.8, True) == pytest.approx(65.34565925887091)
    assert fx.schoenfeld_events(2.0, 0.05, 0.8, True) == pytest.approx(65.34565925887091)


def test_logrank_sample_size_and_monte_carlo() -> None:
    solved = fx.solve_n_logrank(0.6, 0.7, 0.05, 0.8, True)
    # verify_power_reference a_priori, scipy.stats.norm with Schoenfeld noncentrality:
    # power(170) = 0.79567 < 0.8 <= power(172) = 0.80027
    assert solved.n_total == 172
    # ceil(120.3157...) from the Schoenfeld formula row above
    assert solved.required_events == 121
    # Monte Carlo 20000 reps, scipy.stats.logrank, exponential times, administrative censoring
    # calibrated to P(event) = 0.7: 0.7991, MCSE 0.00283
    _within_mcse(fx.power_logrank(86, 86, 0.6, 0.7, 0.05, True).power, 0.7991, 0.00283)
    # same simulation, mean observed events 120.3643, MCSE 0.0417
    _within_mcse(solved.expected_events, 120.3643, 0.0417)
    # HR 0.5, P(event) 0.5, N=132: 0.7978, MCSE 0.00284; a_priori bracket (scipy.stats.norm):
    # power(130) = 0.79792 < 0.8 <= power(132) = 0.80389
    assert fx.solve_n_logrank(0.5, 0.5, 0.05, 0.8, True).n_total == 132
    _within_mcse(fx.power_logrank(66, 66, 0.5, 0.5, 0.05, True).power, 0.7978, 0.00284)
    # scipy.stats.norm with Schoenfeld noncentrality: power(410) = 0.79875 < 0.8 <= 0.80066
    assert fx.solve_n_logrank(0.7, 0.6, 0.05, 0.8, True).n_total == 412


def test_logrank_rejects_null_effect() -> None:
    with pytest.raises(PowerComputationError):
        fx.power_logrank(50, 50, 1.0, 0.5, 0.05, True)
    with pytest.raises(PowerComputationError):
        fx.power_logrank(50, 50, 0.7, 0.0, 0.05, True)
