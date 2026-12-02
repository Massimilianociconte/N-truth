"""Modalita post hoc, sensibilita e compromesso.

Riferimenti da ``scripts/verify_power_reference.py`` (scipy 1.18.1): potenze con
``scipy.stats.nct``/``ncf``, radici con ``scipy.optimize.brentq``.
"""

from __future__ import annotations

import math

import pytest

from ntruth.power.errors import PowerBlockedError
from ntruth.power.modes import (
    AnalysisMode,
    EffectDirection,
    PowerDesign,
    compromise,
    effect_to_magnitude,
    magnitude_to_effect,
    post_hoc,
    resolve_sizes,
    sensitivity,
    supported_families,
)
from ntruth.power.schema import PowerFamily, Tail

T2 = PowerFamily.T_TWO_SAMPLE
ANOVA = PowerFamily.ANOVA_ONEWAY

#: Disegno minimo per ogni famiglia (solo i campi obbligatori).
DESIGNS: dict[PowerFamily, PowerDesign] = {
    PowerFamily.Z_TWO_PROPORTIONS: PowerDesign(p_baseline=0.3),
    PowerFamily.FISHER_OR_TWO_PROPORTIONS: PowerDesign(p_baseline=0.3),
    PowerFamily.ANOVA_ONEWAY: PowerDesign(n_groups_k=3),
    PowerFamily.ANOVA_FACTORIAL: PowerDesign(n_groups_k=6, n_tested_q=2),
    PowerFamily.ANCOVA: PowerDesign(n_groups_k=3, n_covariates=1),
    PowerFamily.RM_ANOVA_WITHIN: PowerDesign(n_measurements_m=3, rm_correlation=0.5),
    PowerFamily.RM_ANOVA_BETWEEN: PowerDesign(n_groups_k=2, n_measurements_m=3, rm_correlation=0.5),
    PowerFamily.RM_ANOVA_INTERACTION: PowerDesign(
        n_groups_k=2, n_measurements_m=3, rm_correlation=0.5
    ),
    PowerFamily.REGRESSION_OMNIBUS: PowerDesign(n_predictors_p=3),
    PowerFamily.REGRESSION_INCREASE: PowerDesign(n_predictors_p=5, n_tested_q=2),
    PowerFamily.CHI2_GOF: PowerDesign(chi2_df=3),
    PowerFamily.CHI2_CONTINGENCY: PowerDesign(chi2_df=2),
    PowerFamily.BINOMIAL_EXACT: PowerDesign(p_baseline=0.5),
    PowerFamily.MCNEMAR: PowerDesign(p_discordant=0.3),
    PowerFamily.LOGISTIC_WALD: PowerDesign(p_baseline=0.3),
    PowerFamily.POISSON_RATE: PowerDesign(base_rate=1.0, exposure=1.0),
    PowerFamily.LOGRANK: PowerDesign(event_probability=0.6),
}


_TOTAL_FAMILIES = frozenset(
    {
        PowerFamily.T_ONE_SAMPLE,
        PowerFamily.T_PAIRED,
        PowerFamily.ANOVA_FACTORIAL,
        PowerFamily.RM_ANOVA_WITHIN,
        PowerFamily.REGRESSION_OMNIBUS,
        PowerFamily.REGRESSION_INCREASE,
        PowerFamily.CHI2_GOF,
        PowerFamily.CHI2_CONTINGENCY,
        PowerFamily.BINOMIAL_EXACT,
        PowerFamily.MCNEMAR,
        PowerFamily.LOGISTIC_WALD,
        PowerFamily.CORRELATION,
        PowerFamily.WILCOXON_SIGNED_RANK,
    }
)


def test_every_family_is_supported() -> None:
    assert set(supported_families()) == set(PowerFamily)


def test_post_hoc_t2_matches_noncentral_t() -> None:
    # scipy.stats.nct, df=38, delta = 0.5 sqrt(10), both tails
    result = post_hoc(T2, PowerDesign(), effect=0.5, alpha=0.05, n_per_group=(20, 20))
    assert result.mode is AnalysisMode.POST_HOC
    assert result.power == pytest.approx(0.33793902892504113, abs=1e-8)
    assert result.beta == pytest.approx(1.0 - 0.33793902892504113, abs=1e-8)
    assert result.noncentrality == pytest.approx(0.5 * math.sqrt(10.0))
    assert result.degrees_of_freedom == (38.0,)
    assert result.critical_value is not None and result.critical_value > 2.0
    assert result.n_total == 40 and result.n_per_group == (20, 20)


def test_post_hoc_anova_and_bonferroni() -> None:
    # scipy.stats.ncf, lambda = f^2 N = 3.75, df = (2, 57)
    anova = post_hoc(ANOVA, PowerDesign(n_groups_k=3), effect=0.25, alpha=0.05, n_per_group=(20,))
    assert anova.power == pytest.approx(0.3744310762563546, abs=1e-8)
    assert anova.n_total == 60
    # scipy.stats.nct at alpha = 0.05 / 3
    bonf = post_hoc(
        T2, PowerDesign(), effect=0.5, alpha=0.05, n_per_group=(20, 20), multiplicity_m=3
    )
    assert bonf.power == pytest.approx(0.19167293274995165, abs=1e-8)
    assert bonf.alpha_effective == pytest.approx(0.05 / 3)
    assert bonf.multiplicity_m == 3


def test_sensitivity_matches_brentq_references() -> None:
    # brentq on scipy.stats.nct power, n = 8/8, power 0.8
    t2 = sensitivity(T2, PowerDesign(), alpha=0.05, target_power=0.8, n_per_group=(8, 8))
    assert t2.attainable
    assert t2.effect == pytest.approx(1.5066342278766858, abs=1e-6)
    assert t2.power == pytest.approx(0.8, abs=1e-6)
    # brentq on scipy.stats.ncf, k = 3, n = 20/group, power 0.9
    anova = sensitivity(
        ANOVA, PowerDesign(n_groups_k=3), alpha=0.05, target_power=0.9, n_per_group=(20,)
    )
    assert anova.effect == pytest.approx(0.47161964077280527, abs=1e-6)
    # brentq on the Hotelling-density power, n = 30, two-sided
    corr = sensitivity(
        PowerFamily.CORRELATION, PowerDesign(), alpha=0.05, target_power=0.8, n_total=30
    )
    assert corr.effect == pytest.approx(0.4852080103212429, abs=1e-6)


@pytest.mark.parametrize(
    ("q", "reference"),
    # brentq on beta(alpha) = q alpha with scipy.stats.nct, d = 0.5, n = 20/20
    [(1.0, 0.2956960301379888), (4.0, 0.12325344808075518)],
)
def test_compromise_t2(q: float, reference: float) -> None:
    result = compromise(T2, PowerDesign(), effect=0.5, q_ratio=q, n_per_group=(20, 20))
    assert result.attainable
    assert result.alpha_nominal == pytest.approx(reference, abs=1e-7)
    assert result.beta == pytest.approx(q * result.alpha_nominal, rel=1e-6)
    assert result.q_ratio == q
    assert any("compromise" in note.en for note in result.notes)


def test_compromise_anova() -> None:
    # brentq on beta(alpha) = 4 alpha with scipy.stats.ncf, f = 0.25, k = 3, n = 20/group
    result = compromise(
        ANOVA, PowerDesign(n_groups_k=3), effect=0.25, q_ratio=4.0, n_per_group=(20,)
    )
    assert result.alpha_nominal == pytest.approx(0.11610646621827066, abs=1e-7)


def test_compromise_blocks_discrete_binomial() -> None:
    with pytest.raises(PowerBlockedError) as excinfo:
        compromise(
            PowerFamily.BINOMIAL_EXACT,
            PowerDesign(p_baseline=0.5),
            effect=0.2,
            q_ratio=1.0,
            n_total=20,
        )
    assert excinfo.value.code == "compromise_not_supported"


def test_sensitivity_not_attainable_is_typed() -> None:
    result = sensitivity(
        PowerFamily.CORRELATION, PowerDesign(), alpha=0.001, target_power=0.99, n_total=4
    )
    assert result.attainable is False
    assert result.effect is None


@pytest.mark.parametrize("family", sorted(PowerFamily, key=lambda item: item.value))
def test_every_family_runs_all_modes(family: PowerFamily) -> None:
    design = DESIGNS.get(family, PowerDesign())
    sizes = {"n_per_group": (30,)} if family not in _TOTAL_FAMILIES else {"n_total": 60}
    found = sensitivity(family, design, alpha=0.05, target_power=0.8, **sizes)
    assert found.attainable, family
    assert found.effect is not None
    assert found.power == pytest.approx(0.8, abs=0.02 if family.value == "BINOMIAL_EXACT" else 1e-4)
    back = post_hoc(family, design, effect=found.effect, alpha=0.05, **sizes)
    assert back.power == pytest.approx(found.power, abs=1e-6)
    for result in (found, back):
        assert result.strategy == "HANDOFF_ONLY"
        assert result.scientific_validation_status == "not_performed"


def test_ratio_effects_use_log_magnitude_and_direction() -> None:
    assert effect_to_magnitude(PowerFamily.LOGRANK, 0.5) == pytest.approx(math.log(2.0))
    assert effect_to_magnitude(PowerFamily.LOGRANK, 2.0) == pytest.approx(math.log(2.0))
    # log-rank defaults to a hazard reduction; an explicit INCREASE flips it
    assert magnitude_to_effect(PowerFamily.LOGRANK, PowerDesign(), math.log(2.0)) == (
        pytest.approx(0.5)
    )
    up = PowerDesign(direction=EffectDirection.INCREASE)
    assert magnitude_to_effect(PowerFamily.LOGRANK, up, math.log(2.0)) == pytest.approx(2.0)


def test_resolve_sizes_follows_allocation() -> None:
    assert resolve_sizes(T2, PowerDesign(allocation_ratio=1.5), n_per_group=(10,)) == (
        (10, 15),
        25,
    )
    assert resolve_sizes(ANOVA, PowerDesign(n_groups_k=3), n_per_group=(7,)) == ((7, 7, 7), 21)
    assert resolve_sizes(PowerFamily.CORRELATION, PowerDesign(), n_total=40) == ((40,), 40)


def test_one_sided_needs_a_directional_family() -> None:
    with pytest.raises(PowerBlockedError) as excinfo:
        post_hoc(
            PowerFamily.CHI2_GOF,
            PowerDesign(chi2_df=3),
            effect=0.3,
            alpha=0.05,
            tail=Tail.ONE_SIDED,
            n_total=50,
        )
    assert excinfo.value.code == "tail_not_supported"
