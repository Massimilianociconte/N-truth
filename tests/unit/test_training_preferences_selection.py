"""Coppie di preferenza, sonde a coppie minime, selezione del checkpoint e manifest."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ntruth.training.canonical import forbidden_target_paths
from ntruth.training.contrast_probes import CONTRAST_FAMILIES, generate_probes
from ntruth.training.preference_pairs import build_pairs, changed_paths, to_dpo_row, to_kto_rows
from ntruth.training.run_manifest import build_run_manifest
from ntruth.training.selection import (
    CandidateMetrics,
    HoldoutAuthorizationError,
    SelectionCriteria,
    authorize_test_run,
    select_checkpoint,
)


def _canonical(target: dict[str, object], text: str, eligible: bool = True) -> dict[str, object]:
    return {
        "sample_id": "p0:1",
        "input_text": text,
        "target": target,
        "eligibility": {"training_eligible": eligible, "evaluation_eligible": True},
        "groups": {"study_family_id": "graph:1"},
        "metadata": {
            "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": text}]
        },
    }


TARGET = {
    "counts": [
        {"quantifier": "EXACT", "value": 8, "unit_label": "Well", "evidence_ids": ["e1"]},
        {
            "quantifier": "NOT_REPORTED",
            "value": None,
            "unit_label": "Plate",
            "evidence_ids": ["e2"],
        },
    ],
    "entities": [
        {"label": "wells", "evidence_ids": ["e1"]},
        {"label": "plates", "evidence_ids": ["e2"]},
        {"label": "cells", "evidence_ids": ["e1"]},
    ],
    "relations": [
        {
            "relation_type": "nested_in",
            "source_label": "wells",
            "target_label": "plates",
            "evidence_ids": ["e1"],
        }
    ],
    "evidence_spans": [{"start": 10, "end": 15, "text": "wells"}],
}
TEXT = "We used 8 wells of cells on plates; the number of plates is not reported."


def test_each_rejected_differs_from_chosen_in_one_place() -> None:
    pairs = build_pairs([_canonical(TARGET, TEXT)])
    operators = {pair.operator for pair in pairs}
    assert {
        "invented_value",
        "reversed_relation",
        "unit_swap",
        "forbidden_verdict",
        "hallucinated_relation",
    } <= operators
    for pair in pairs:
        assert pair.chosen == TARGET
        paths = changed_paths(pair.chosen, pair.rejected)
        assert paths, pair.operator
        roots = {path.split("]")[0] for path in paths}
        assert len(roots) == 1, (pair.operator, paths)
    verdict = next(pair for pair in pairs if pair.operator == "forbidden_verdict")
    assert forbidden_target_paths(verdict.rejected) == ["$.n_independent"]


def test_unsupported_or_ineligible_chosen_answers_produce_no_pairs() -> None:
    unsupported = {**TARGET, "counts": [{"quantifier": "EXACT", "value": 12, "unit_label": "Well"}]}
    assert build_pairs([_canonical(unsupported, TEXT)]) == []
    assert build_pairs([_canonical(TARGET, TEXT, eligible=False)]) == []
    assert build_pairs([_canonical(TARGET, TEXT, eligible=False)], require_training_eligible=False)


def test_trl_formats() -> None:
    pair = build_pairs([_canonical(TARGET, TEXT)], operators=["unit_swap"])[0]
    row = to_dpo_row(pair)
    assert row["prompt"][-1]["role"] == "user"
    assert json.loads(row["chosen"][0]["content"]) == TARGET
    labels = [item["label"] for item in to_kto_rows(pair)]
    assert labels == [True, False]


def test_contrast_probes_are_unique_minimal_pairs() -> None:
    probes = list(generate_probes())
    assert len({(probe.family, probe.text) for probe in probes}) == len(probes)
    by_pair: dict[str, list[object]] = {}
    for probe in probes:
        by_pair.setdefault(probe.pair_id, []).append(probe)
    assert all(len(items) == 2 for items in by_pair.values())
    for items in by_pair.values():
        a, b = items
        assert a.expected != b.expected and a.decisive_field == b.decisive_field  # type: ignore[attr-defined]
    assert {probe.family for probe in probes} == {family.name for family in CONTRAST_FAMILIES}
    # Nessuna sonda chiede un verdetto del motore.
    assert not {probe.decisive_field for probe in probes} & {
        "experimental_unit",
        "n_independent",
        "pseudoreplication_verdict",
    }


BASE = CandidateMetrics(
    name="base",
    core_quality=0.40,
    core_quality_ci_low=0.35,
    critical_error_rate=0.10,
    unsupported_inference_rate=0.20,
    schema_valid_rate=0.60,
    forbidden_verdict_rate=0.0,
    expected_calibration_error=0.15,
    ood_degradation=0.20,
    peak_memory_gib=6.0,
    latency_p95_seconds=8.0,
    tokens_per_second=40.0,
)


def test_base_is_kept_when_no_candidate_improves_robustly() -> None:
    lucky = replace(BASE, name="lucky", core_quality=0.50, core_quality_ci_low=0.36)
    decision = select_checkpoint(BASE, [lucky])
    assert decision.selected == "base"
    assert "non robusto" in " ".join(decision.rejected["lucky"])


def test_critical_errors_veto_a_better_scoring_candidate() -> None:
    risky = replace(
        BASE, name="risky", core_quality=0.7, core_quality_ci_low=0.65, critical_error_rate=0.12
    )
    safe = replace(
        BASE,
        name="safe",
        core_quality=0.6,
        core_quality_ci_low=0.5,
        critical_error_rate=0.05,
        unsupported_inference_rate=0.1,
    )
    decision = select_checkpoint(BASE, [risky, safe], SelectionCriteria())
    assert decision.selected == "safe"
    assert "errori critici" in " ".join(decision.rejected["risky"])


def test_test_set_is_authorized_once_and_only_for_the_selected_checkpoint(tmp_path: Path) -> None:
    safe = replace(BASE, name="safe", core_quality_ci_low=0.5, critical_error_rate=0.05)
    decision = select_checkpoint(BASE, [safe])
    ledger = tmp_path / "ledger.jsonl"
    with pytest.raises(HoldoutAuthorizationError):
        authorize_test_run(decision, "base", ledger)
    authorize_test_run(decision, "safe", ledger)
    with pytest.raises(HoldoutAuthorizationError, match="gia autorizzato"):
        authorize_test_run(decision, "safe", ledger)


def test_run_id_depends_on_inputs_not_on_time(tmp_path: Path) -> None:
    data = tmp_path / "manifest.json"
    data.write_text("{}")
    common = {
        "repo": Path.cwd(),
        "stage": "sft",
        "model": {"id": "m"},
        "data_manifests": [data],
        "seeds": [13],
    }
    first = build_run_manifest(
        config={"lr": 1e-4}, started_at=datetime(2026, 9, 27, tzinfo=UTC), **common
    )
    again = build_run_manifest(
        config={"lr": 1e-4}, started_at=datetime(2026, 9, 28, tzinfo=UTC), **common
    )
    other = build_run_manifest(
        config={"lr": 2e-4}, started_at=datetime(2026, 9, 27, tzinfo=UTC), **common
    )
    assert first["run_id"] == again["run_id"] != other["run_id"]
    assert first["data_manifests_sha256"][str(data)]
    assert "numpy" in first["packages"]
