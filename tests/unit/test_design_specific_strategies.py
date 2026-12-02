"""Rimedi candidati derivati dai fatti del blocco (anche con unita non determinata)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import analyze_directory

from ntruth.reporting.positive import build_positive_output

FIXTURES = Path(__file__).resolve().parents[1] / "scientific_fixtures"


def _strategies(case: str, tmp_path: Path, language: str = "it") -> tuple[str, ...]:
    result = analyze_directory(FIXTURES / case, tmp_path / case)
    return build_positive_output(result.block, language=language).candidate_analysis_strategies


@pytest.mark.parametrize(
    ("case", "fragment"),
    [
        ("uc13_cage_water", "unita «gabbia»"),
        ("uc15_split_plot_genotype", "unita «animale»"),
        ("uc14_representative_experiment", "Includere tutti gli esperimenti"),
        ("uc16_repeated_timepoints", "profilo di quell'unita"),
        ("uc17_multiple_outcomes", "esito primario prespecificato"),
        ("uc19_control_fixed_two_group", "variabilita del controllo"),
        ("uc20_days_as_blocks", "come blocco"),
    ],
)
def test_design_facts_produce_a_matching_remedy(case: str, fragment: str, tmp_path: Path) -> None:
    assert any(fragment in item for item in _strategies(case, tmp_path)), _strategies(
        case, tmp_path
    )


def test_no_aggregation_remedy_when_model_represents_the_application_unit(tmp_path: Path) -> None:
    strategies = _strategies("uc18_mixed_model_correct", tmp_path)
    assert not any("riassumere le misure per unita" in item for item in strategies)


def test_remedies_are_localised_without_internal_type_names(tmp_path: Path) -> None:
    english = _strategies("uc13_cage_water", tmp_path, language="en")
    assert any("treated cage units" in item for item in english)
    assert not any("Cage" in item for item in english)
