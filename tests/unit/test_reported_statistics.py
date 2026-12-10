"""Ricalcolo dei p riportati e gradi di liberta contro unita dichiarate.

I valori attesi dei p sono stati confrontati con scipy (errore relativo < 1e-10 su
3000 casi casuali per t, F, chi2, r e z); qui restano i casi di contratto.
"""

from __future__ import annotations

import pytest

from ntruth.extract.text_extract import (
    REPORTED_DF_EXCEEDS_UNITS,
    REPORTED_STATISTIC_DECISION_ERROR,
    REPORTED_STATISTIC_INCONSISTENT,
)
from ntruth.forensics import check_text, compare_with_units, find_reported_tests


@pytest.mark.parametrize(
    ("text", "status", "expected_p"),
    [
        ("t(28) = 2.20, p = .036", "consistent", 0.03623),
        ("t(28) = 2.20, p = .010", "inconsistent", 0.03623),
        ("F(1, 18) = 2.10, p < .05", "decision_error", 0.16450),
        ("F(2, 27) = 4.35, p = .023", "consistent", 0.02304),
        ("χ2(1, N = 90) = 4.20, p = .04", "consistent", 0.04042),
        ("r(28) = .45, p = .01", "consistent", 0.01259),
        ("z = 2.5, p = .012", "consistent", 0.01242),
        ("t = 2.1, df = 18, p = 0.05", "consistent", 0.05009),
        ("F (1,100) = 12.5, P < 0.001", "consistent", 0.0006183),
        ("t(30) = 6.1, p = 1.1e-6", "consistent", 1.0546e-06),
        ("t(30) = 6.1, p = 1.2 \N{MULTIPLICATION SIGN} 10^-5", "inconsistent", 1.0546e-06),
        ("F(1, 18) = 2,10, p < 0,05", "decision_error", 0.16450),
        ("t(28) = \N{MINUS SIGN}2.20, p = .036", "consistent", 0.03623),
        ("t(18) = 1.20, p = 0.03", "decision_error", 0.24570),
    ],
)
def test_recomputed_p_and_status(text: str, status: str, expected_p: float) -> None:
    [check] = check_text(text).checks
    assert check.status == status, check.note
    assert check.computed_p == pytest.approx(expected_p, rel=2e-3)


def test_rounding_of_the_statistic_is_tolerated() -> None:
    # t = 2.10 esatto da p = 0.0486, fuori da 0.0490 +/- 0.00005; ma t riportato
    # a due decimali sta fra 2.095 e 2.105, con p fra 0.0481 e 0.0491.
    [check] = check_text("t(20) = 2.10, p = .0490").checks
    assert check.status == "consistent"


def test_p_equal_zero_means_below_the_last_digit() -> None:
    [check] = check_text("F(1, 40) = 25.1, p = 0.000").checks
    assert check.status == "consistent"


def test_one_tailed_context_is_accepted_only_when_declared() -> None:
    two_tailed = check_text("Two-sided t(20) = 1.80, p = .043").checks[0]
    assert two_tailed.status == "decision_error"
    one_tailed = check_text("Right-tailed t(20) = 1.80, p = .043").checks[0]
    assert one_tailed.status == "consistent"
    assert one_tailed.one_tailed_considered


def test_implied_units_from_degrees_of_freedom() -> None:
    checks = check_text(
        "t(18) = 2.5, p = .022; independent-groups one-way ANOVA: F(2, 27) = 4.35, p = .023"
    ).checks
    assert checks[0].implied_n == (19, 20)
    assert checks[1].implied_n == (30,)


def test_degrees_of_freedom_beyond_declared_units_are_flagged() -> None:
    report = check_text(
        "Between-subjects one-way ANOVA: F(1, 98) = 6.20, p = 0.014; t(18) = 2.5, p = .022"
    )
    flagged = compare_with_units(report, declared_units=20, unit_label="Dam")
    assert [item.implied_min_n for item in flagged] == [100]
    assert "Dam" in flagged[0].note


def test_z_without_p_and_impossible_values_are_ignored() -> None:
    assert find_reported_tests("the z = 3 plane and r(10) = 1.4, p = .01") == []


def _extract(markdown: str, tmp_path):  # type: ignore[no-untyped-def]
    from ntruth.extract.text_extract import extract_from_document
    from ntruth.ingest.project import Project
    from ntruth.parsers.registry import build_document_ir

    source = tmp_path / "paper.md"
    source.write_text(markdown, encoding="utf-8")
    project = Project.create(tmp_path / "workspace")
    project.add(source)
    return extract_from_document(build_document_ir(project))


def test_extraction_reports_inconsistencies_and_subordinate_units(tmp_path) -> None:  # type: ignore[no-untyped-def]
    result = _extract(
        "# Methods\n\nTwenty pregnant dams were randomly assigned to vehicle or BPA "
        "(n = 10 per group).\n\n# Results\n\nFor 20 dams in total, between-subjects one-way ANOVA: F(1, 98) = 6.20, "
        "p = 0.014. Licking did not differ, t(18) = 1.20, p = 0.03. Grooming: "
        "two-sided t(18) = 2.50, p = 0.01.\n",
        tmp_path,
    )
    kinds = {process.kind: process for process in result.processes}
    assert REPORTED_STATISTIC_DECISION_ERROR in kinds
    assert REPORTED_STATISTIC_INCONSISTENT in kinds
    units = kinds[REPORTED_DF_EXCEEDS_UNITS]
    assert units.value == 100
    assert str(units.node_type) == "Dam"
    assert units.evidence is not None and units.evidence.text.startswith("F(1, 98)")


def test_per_group_counts_never_trigger_the_units_check(tmp_path) -> None:  # type: ignore[no-untyped-def]
    result = _extract(
        "# Methods\n\nMice were randomly assigned to vehicle or drug, 10 mice per group.\n\n"
        "# Results\n\nThe groups differed, t(18) = 2.50, p = 0.022.\n",
        tmp_path,
    )
    assert all(process.kind != REPORTED_DF_EXCEEDS_UNITS for process in result.processes)


def test_unlinked_cohort_count_does_not_accuse_a_different_analysis(tmp_path) -> None:  # type: ignore[no-untyped-def]
    result = _extract(
        "# Methods\n\nTwenty mice were randomly assigned to vehicle or drug.\n\n"
        "# Results\n\nExternal cohort: independent-groups one-way ANOVA: "
        "F(1, 98) = 6.20, p = .014.\n",
        tmp_path,
    )
    assert all(process.kind != REPORTED_DF_EXCEEDS_UNITS for process in result.processes)
