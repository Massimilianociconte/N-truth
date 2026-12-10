"""Counterexamples where the printed statistic does not identify design or sidedness."""

from __future__ import annotations

import math

from ntruth.forensics import check_text, compare_with_units


def test_repeated_f_does_not_invent_independent_participants() -> None:
    # 12 people at four occasions: within-subjects df = (3, 11 * 3).
    report = check_text("Repeated-measures ANOVA in 12 participants: F(3, 33) = 2.90, p = .05.")
    assert report.checks[0].implied_n == ()
    assert not compare_with_units(report, 12, "participants")


def test_only_scoped_independent_one_way_anova_implies_n() -> None:
    report = check_text(
        "Independent-groups one-way ANOVA: F(1, 98) = 6.20, p = .014; "
        "mixed-effects model: F(1, 97.4) = 6.20, p = .014; "
        "unlabelled result: F(3, 33) = 2.90, p = .05."
    )
    assert [c.implied_n for c in report.checks] == [(100,), (), ()]
    assert [u.implied_min_n for u in compare_with_units(report, 20, "participants")] == [100]


def test_one_sided_mention_cannot_clear_a_different_two_sided_test() -> None:
    report = check_text("A secondary one-sided test was planned. Two-sided z = 1.80, p = .036.")
    assert report.checks[0].status == "decision_error"
    assert not report.checks[0].one_tailed_considered


def test_negated_or_unspecified_direction_cannot_certify_half_p() -> None:
    for phrase in ("No one-sided test was used", "One-tailed test", "Unknown sidedness"):
        [check] = check_text(f"{phrase}: z = 1.80, p = .036.").checks
        assert check.status == "not_checkable"
        assert not check.one_tailed_considered


def test_explicit_tail_respects_signed_statistic_and_returns_matching_p() -> None:
    for direction, statistic, reported, expected in (
        ("right", "-1.96", ".975", 0.97500210485178),
        ("left", "-1.96", ".025", 0.02499789514822),
        ("right", "1.96", ".025", 0.02499789514822),
    ):
        [check] = check_text(f"{direction}-tailed z = {statistic}, p = {reported}.").checks
        assert check.status == "consistent"
        assert check.one_tailed_considered and check.computed_p is not None
        assert math.isclose(check.computed_p, expected, abs_tol=1e-8)
        assert check.computed_range is not None
        assert check.computed_range[0] <= check.computed_p <= check.computed_range[1]
    [wrong] = check_text("Right-tailed z = -1.96, p = .025.").checks
    assert wrong.status == "decision_error"


def test_two_statistics_without_a_clause_boundary_do_not_share_a_direction() -> None:
    report = check_text("Right-tailed z = 1.80, p = .036 and z = 1.80, p = .072.")
    assert [c.status for c in report.checks] == ["not_checkable", "not_checkable"]
