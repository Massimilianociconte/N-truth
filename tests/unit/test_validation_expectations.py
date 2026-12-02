"""Valutazione delle aspettative di un caso di riferimento sull'output della pipeline."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import AnalyzeFixture

from ntruth.validation import score_expectations, summarize

FIXTURES = Path(__file__).parents[1] / "scientific_fixtures"


@pytest.fixture
def cage_water(analyze: AnalyzeFixture):
    # UC13: farmaco nell'acqua di ogni gabbia, analisi per topo.
    return analyze(FIXTURES / "uc13_cage_water")


def test_units_alerts_and_negative_checks_are_scored(cage_water) -> None:
    results = score_expectations(
        cage_water,
        [
            {"id": "A", "check": "application_unit", "expected": "Cage"},
            {"id": "B", "check": "alert_any", "expected": ["GEN-011"]},
            {"id": "C", "check": "risk_not_on_unit", "expected": {"analytical_unit": "Cell"}},
            {"id": "D", "check": "application_unit", "expected": "Dam"},
            {"id": "E", "check": "reporting_forensics", "expected": ["R1"], "text_only": False},
        ],
    )
    scores = {item.expectation_id: item.score for item in results}
    assert scores == {"A": 1.0, "B": 1.0, "C": 1.0, "D": 0.0, "E": 0.0}
    summary = summarize(results)
    assert summary["passed"] == 3 and summary["missed"] == 2
    assert summary["score_text_only"] == 0.75


def test_factor_levels_report_recall_and_precision(cage_water) -> None:
    (result,) = score_expectations(
        cage_water, [{"id": "L", "check": "factor_levels", "expected": ["drug", "placebo"]}]
    )
    assert result.score == 0.5
    assert result.note.startswith("richiamo 1/2")


def test_unknown_checks_fail_loudly(cage_water) -> None:
    with pytest.raises(ValueError, match="sconosciuto"):
        score_expectations(cage_water, [{"id": "X", "check": "vibes", "expected": None}])
