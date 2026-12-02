"""Strumento di pianificazione in vivo: unita dichiarate, sample sheet, lista con seme.

Fuori dalla pipeline di derivazione: nessuna unita sperimentale derivata, nessun
test raccomandato, ``scientific_validation_status`` sempre ``not_performed``.
"""

from __future__ import annotations

import ast
import csv
import io
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from ntruth.prospective import in_vivo as iv
from ntruth.reporting.safe_methods import (
    SafeMethodsRecordPhase,
    render_safe_methods,
    validate_against_record,
)

REPO = Path(__file__).resolve().parents[2]


def _request(template: str = "animal_individual", **overrides: Any) -> iv.InVivoPlanRequest:
    payload: dict[str, Any] = {
        "template_id": template,
        "title": "Prenatal exposure pilot",
        "species_strain": "C57BL/6J",
        "factor_id": "treatment",
        "factor_levels": ["vehicle", "drug"],
        "endpoint_id": "body_weight",
        "timepoint_id": "P21",
        "allocation_units_per_level": 4,
        "seed": 20261202,
    }
    if template == "dam_litter":
        payload["pups_per_litter"] = 3
    if template == "cage_level":
        payload["animals_per_cage"] = 2
    payload.update(overrides)
    return iv.InVivoPlanRequest.model_validate(payload)


def _rows(result: iv.InVivoPlanResult) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result.sample_sheet_csv)))


def _power_payload(unit: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "query_id": "IQ-IV-1",
        "factor_id": "treatment",
        "contrast_id": "vehicle_vs_drug",
        "endpoint_id": "body_weight",
        "endpoint_type": "CONTINUOUS",
        "family": "T_TWO_SAMPLE",
        "alpha": 0.05,
        "target_power": 0.8,
        "assignment_event_id": "ASSIGN-DAMS",
        "experimental_unit_type": unit,
        "sesoi": {
            "source": "DECLARED_SESOI",
            "value": 0.8,
            "effect_scale": "d",
            "endpoint_id": "body_weight",
            "contrast_id": "vehicle_vs_drug",
            "rationale": "SESOI declared by the team from a documented biological prior.",
        },
        "cohen_d": 0.8,
    }
    payload.update(overrides)
    return payload


# --- template e ID ----------------------------------------------------------


def test_animal_individual_sheet_columns_ids_and_balance() -> None:
    result = iv.build_in_vivo_plan(_request())
    header = result.sample_sheet_csv.splitlines()[0].split(",")
    assert tuple(header) == iv.IN_VIVO_SAMPLE_SHEET_COLUMNS == result.sample_sheet_columns
    assert header == [
        "animal_id",
        "dam_id",
        "litter_id",
        "cage_id",
        "sex",
        "cohort_id",
        "allocation_unit_id",
        "factor_level",
        "endpoint_id",
        "timepoint_id",
        "lifecycle_status",
        "exclusion_reason",
    ]
    rows = _rows(result)
    assert [row["animal_id"] for row in rows] == [f"M-{i:03d}" for i in range(1, 9)]
    assert all(row["animal_id"] == row["allocation_unit_id"] for row in rows)
    assert {row["lifecycle_status"] for row in rows} == {"planned"}
    assert Counter(entry.factor_level for entry in result.randomisation.entries) == {
        "vehicle": 4,
        "drug": 4,
    }
    units = result.declared_units
    assert units.status == "DECLARED_NOT_DERIVED"
    assert units.status_label_en == "declared by the researcher, not derived"
    assert (units.allocation_unit, units.measured_on_unit) == ("animal", "animal")


def test_dam_litter_randomises_dams_only_and_pups_inherit_the_dam_level() -> None:
    result = iv.build_in_vivo_plan(_request("dam_litter"))
    entries = result.randomisation.entries
    assert result.randomisation.allocation_unit == "dam"
    assert [entry.allocation_unit_id for entry in entries] == [f"DAM-{i:03d}" for i in range(1, 9)]
    assert not any("PUP" in entry.allocation_unit_id for entry in entries)
    level_by_dam = {entry.allocation_unit_id: entry.factor_level for entry in entries}
    rows = _rows(result)
    assert len(rows) == 8 * 3
    assert rows[0]["animal_id"] == "PUP-001-01"
    assert rows[0]["litter_id"] == "LIT-001"
    for row in rows:
        dam = row["dam_id"]
        number = dam.removeprefix("DAM-")
        assert re.fullmatch(rf"PUP-{number}-\d{{2}}", row["animal_id"])
        assert row["litter_id"] == f"LIT-{number}"
        assert row["allocation_unit_id"] == dam
        assert row["factor_level"] == level_by_dam[dam]
    units = result.declared_units
    assert (units.allocation_unit, units.measured_on_unit) == ("dam", "pup")
    assert units.nesting_en == "pup within litter within dam"
    assert "pups are never randomised individually" in result.methods_draft


def test_cage_level_numbers_animals_across_cages() -> None:
    result = iv.build_in_vivo_plan(_request("cage_level"))
    rows = _rows(result)
    assert [row["animal_id"] for row in rows] == [f"M-{i:03d}" for i in range(1, 17)]
    assert rows[0]["cage_id"] == "CAGE-01" and rows[-1]["cage_id"] == "CAGE-08"
    by_cage: dict[str, set[str]] = {}
    for row in rows:
        by_cage.setdefault(row["cage_id"], set()).add(row["factor_level"])
    assert all(len(levels) == 1 for levels in by_cage.values())
    assert [entry.allocation_unit_id for entry in result.randomisation.entries] == [
        f"CAGE-{i:02d}" for i in range(1, 9)
    ]
    assert result.declared_units.housing_unit == "cage"


def test_csv_cells_are_formula_neutralised() -> None:
    result = iv.build_in_vivo_plan(_request(endpoint_id="=HYPERLINK(1)"))
    assert all(not row["endpoint_id"].startswith("=") for row in _rows(result))


# --- randomizzazione --------------------------------------------------------


def test_same_seed_same_list_and_plan() -> None:
    first = iv.build_in_vivo_plan(_request())
    second = iv.build_in_vivo_plan(_request())
    assert first == second
    assert iv.in_vivo_plan_checksum(first) == iv.in_vivo_plan_checksum(second)
    assert first.randomisation.seed == 20261202
    assert first.randomisation.seed_source == "researcher"
    assert first.randomisation.algorithm == iv.RANDOMISATION_ALGORITHM
    assert first.randomisation.rng == iv.RANDOMISATION_RNG
    other = iv.build_in_vivo_plan(_request(seed=7, allocation_units_per_level=20))
    again = iv.build_in_vivo_plan(_request(seed=8, allocation_units_per_level=20))
    assert other.randomisation.entries != again.randomisation.entries


def test_missing_seed_is_drawn_from_secrets_and_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn: list[int] = []

    def fake_randbits(bits: int) -> int:
        drawn.append(bits)
        return 123456789

    monkeypatch.setattr(iv.secrets, "randbits", fake_randbits)
    result = iv.build_in_vivo_plan(_request(seed=None))
    assert drawn == [63]
    assert result.randomisation.seed == 123456789
    assert result.randomisation.seed_source == "secrets.randbits(63)"
    replay = iv.build_in_vivo_plan(_request(seed=123456789))
    assert replay.randomisation.entries == result.randomisation.entries


def test_blocking_by_cohort_and_sex_is_balanced_within_each_stratum() -> None:
    result = iv.build_in_vivo_plan(
        _request(
            cohort_ids=["C1", "C2"],
            sexes=["F", "M"],
            block_by=["cohort", "sex"],
            allocation_units_per_level=8,
        )
    )
    entries = result.randomisation.entries
    strata = Counter((entry.stratum, entry.factor_level) for entry in entries)
    assert {stratum for stratum, _ in strata} == {
        "cohort=C1;sex=F",
        "cohort=C1;sex=M",
        "cohort=C2;sex=F",
        "cohort=C2;sex=M",
    }
    assert set(strata.values()) == {2}
    assert result.randomisation.blocked_by == (
        iv.InVivoBlockingFactor.COHORT,
        iv.InVivoBlockingFactor.SEX,
    )
    rows = _rows(result)
    assert {(row["cohort_id"], row["sex"]) for row in rows} == {
        ("C1", "F"),
        ("C1", "M"),
        ("C2", "F"),
        ("C2", "M"),
    }


@pytest.mark.parametrize(
    ("template", "overrides", "code"),
    [
        ("animal_individual", {"factor_levels": ["a", "A"]}, "duplicate_levels"),
        ("animal_individual", {"cohort_ids": ["C1", "C1"]}, "duplicate_strata"),
        ("animal_individual", {"pups_per_litter": 3}, "pups_per_litter_template"),
        ("dam_litter", {"pups_per_litter": None}, "pups_per_litter_template"),
        ("cage_level", {"animals_per_cage": None}, "animals_per_cage_template"),
        ("dam_litter", {"sexes": ["F"]}, "dam_litter_sex"),
        ("animal_individual", {"block_by": ["cohort"]}, "block_by_cohort_without_cohorts"),
        ("animal_individual", {"block_by": ["sex"]}, "block_by_sex_without_sexes"),
        (
            "animal_individual",
            {"cohort_ids": ["C1", "C2", "C3"], "allocation_units_per_level": 4},
            "uneven_cells",
        ),
        (
            "animal_individual",
            {
                "cohort_ids": ["C1", "C2", "C3"],
                "block_by": ["cohort"],
                "allocation_units_per_level": 4,
                "factor_levels": ["a", "b", "c"],
            },
            "unbalanced_strata",
        ),
        (
            "animal_individual",
            {"allocation_units_per_level": 1000, "factor_levels": [str(i) for i in range(6)]},
            "too_many_allocation_units",
        ),
        (
            "animal_individual",
            {"power_plan": {"a": 1}, "subsampling": {"b": 2}},
            "power_link_ambiguous",
        ),
    ],
)
def test_incoherent_requests_are_rejected_with_coded_bilingual_errors(
    template: str, overrides: dict[str, Any], code: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        _request(template, **overrides)
    errors = caught.value.errors()
    assert [error["type"] for error in errors] == [code]
    context = errors[0]["ctx"]
    assert context["message_it"] and context["message_en"]


# --- Methods ----------------------------------------------------------------


@pytest.mark.parametrize("template", ["animal_individual", "dam_litter", "cage_level"])
@pytest.mark.parametrize("language", ["en", "it"])
def test_methods_draft_resolves_against_its_planned_record(template: str, language: str) -> None:
    result = iv.build_in_vivo_plan(
        _request(template, language=language, blinding="Outcome assessors are masked")
    )
    record = result.methods_record
    assert record.phase is SafeMethodsRecordPhase.PLANNED
    for sentence in result.methods_sentences:
        validate_against_record(sentence, record)
    assert render_safe_methods(result.methods_sentences, record=record)
    assert record.resolve(f"randomisation:{result.randomisation.list_id}") is not None
    assert record.resolve("blinding:declared") is not None
    assert result.methods_withheld == ()
    title = "# Prospective Methods draft" if language == "en" else "# Bozza prospettica dei Metodi"
    assert result.methods_draft.startswith(title)
    assert "not_performed" in result.methods_draft
    for pattern in (
        r"biological replicates?",
        r"validated design",
        r"independently assigned",
        r"\b(?:was|were) (?:randomi[sz]ed|allocated|treated)\b",
    ):
        assert re.search(pattern, result.methods_draft, flags=re.IGNORECASE) is None


def test_units_intro_does_not_defer_to_an_unsupported_lane() -> None:
    draft = iv.build_in_vivo_plan(_request("dam_litter")).methods_draft
    assert "left to the derivation lane" not in draft
    assert "this aid does not derive experimental-unit identity" in draft
    assert "does not yet support in-vivo profiles" in draft


def test_undeclared_blinding_stays_a_visible_gap() -> None:
    result = iv.build_in_vivo_plan(_request())
    assert "[NOT_REPORTED: blinding" in result.methods_draft
    assert "[NOT_REPORTED: allocation concealment]" in result.methods_draft


def test_hostile_species_text_is_withheld() -> None:
    result = iv.build_in_vivo_plan(
        _request(species_strain="Mice were randomised; validated design")
    )
    assert "were randomised" not in result.methods_draft
    assert result.methods_withheld == ("Animals",)


# --- collegamento alla potenza (solo API stabili di ntruth.power) -----------


def test_power_plan_counted_on_pups_warns_about_unit_mismatch() -> None:
    result = iv.build_in_vivo_plan(_request("dam_litter", power_plan=_power_payload("pup")))
    link = result.power_link
    assert link is not None and link.status == "LINKED" and link.candidate_only is True
    assert link.counted_unit == "pup"
    codes = {warning.code for warning in result.warnings}
    assert "power_unit_mismatch" in codes
    assert f"power-plan:{link.plan_id}" in {
        ref for sentence in result.methods_sentences for ref in sentence.claim_or_evidence_refs
    }
    assert "Candidate-only power plan" in result.methods_draft


def test_power_plan_counted_on_dams_links_without_mismatch() -> None:
    result = iv.build_in_vivo_plan(
        _request("dam_litter", power_plan=_power_payload("dam"), allocation_units_per_level=40)
    )
    link = result.power_link
    assert link is not None and link.status == "LINKED"
    assert link.required_per_group
    assert link.strategy == "HANDOFF_ONLY"
    assert not {warning.code for warning in result.warnings}


def test_blocked_power_plan_is_reported_not_quoted() -> None:
    result = iv.build_in_vivo_plan(
        _request(
            power_plan=_power_payload("animal", assignment_event_id=None, exposure_cluster="room-1")
        )
    )
    link = result.power_link
    assert link is not None and link.status == "BLOCKED"
    assert link.blocked_code == "eu_gate_denied"
    assert {warning.code for warning in result.warnings} == {"power_plan_blocked"}
    assert "[NOT_REPORTED: sample size justification" in result.methods_draft


def test_invalid_power_payload_raises_a_coded_plan_error() -> None:
    with pytest.raises(iv.InVivoPlanError) as caught:
        iv.build_in_vivo_plan(_request(power_plan={"family": "T_TWO_SAMPLE"}))
    assert caught.value.code == "power_plan_invalid"
    detail = caught.value.detail()
    assert detail["code"] == "power_plan_invalid"
    assert detail["message_it"] and detail["message_en"]


def test_subsampling_link_uses_the_planned_pups_per_litter() -> None:
    result = iv.build_in_vivo_plan(
        _request("dam_litter", subsampling={"effect_size_d": 0.8, "icc": 0.3})
    )
    link = result.power_link
    assert link is not None and link.kind == "subsampling" and link.status == "LINKED"
    assert link.counted_unit == "dam"
    assert link.result is not None
    planned_rows = [row for row in link.result["rows"] if row["obs_per_unit"] == 3]
    assert planned_rows and link.required_per_group == (planned_rows[0]["units_per_group"],)
    assert "planned_below_candidate_requirement" in {w.code for w in result.warnings}
    assert "Candidate-only subsampling plan" in result.methods_draft


# --- confini dello strumento ------------------------------------------------


def test_every_output_is_not_performed_and_handoff_only() -> None:
    result = iv.build_in_vivo_plan(
        _request("dam_litter", subsampling={"effect_size_d": 0.8, "icc": 0.3})
    )
    assert result.scientific_validation_status == "not_performed"
    assert result.declared_units.scientific_validation_status == "not_performed"
    assert result.randomisation.scientific_validation_status == "not_performed"
    assert result.power_link is not None
    assert result.power_link.scientific_validation_status == "not_performed"
    assert result.strategy == "HANDOFF_ONLY"
    assert result.derivation_lane_status == "NOT_SUPPORTED_FOR_IN_VIVO_PROFILES"
    assert "in-vivo" in result.derivation_lane_statement_en
    assert result.derivation_lane_statement_it


def test_planning_aid_never_reaches_the_d0_compiler() -> None:
    sources = [
        REPO / "packages/ntruth/prospective/in_vivo.py",
        REPO / "packages/ntruth/prospective/api_routes.py",
        REPO / "packages/ntruth/cli/in_vivo_tools.py",
    ]
    for path in sources:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
                imported.update(f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
        assert not any(
            "d0" in name or "compile" in name or "derivation" in name or "api.app" in name
            for name in imported
        ), (path, imported)
        calls = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert not any("compile" in name for name in calls), (path, calls)
