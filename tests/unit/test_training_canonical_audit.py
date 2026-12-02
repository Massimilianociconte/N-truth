"""Schema canonico, adattatori delle fonti e audit dei dati di training."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ntruth.training.canonical import (
    CanonicalRecord,
    DataOrigin,
    Eligibility,
    LicenseDecision,
    NTruthTask,
    TaskStage,
    forbidden_target_paths,
    seal,
)
from ntruth.training.canonical_sources import from_b4_case, from_p0_alpha, from_processed_public
from ntruth.training.data_audit import (
    AuditRow,
    cross_split_group_leakage,
    exact_duplicates,
    guess_language,
    minhash_signatures,
    near_duplicate_pairs,
    ngram_contamination,
    template_signature,
)

LICENSE = LicenseDecision(license_id="test", training_allowed=True, decision_basis="fixture")


def _record(**overrides: object) -> CanonicalRecord:
    payload: dict[str, object] = {
        "sample_id": "s1",
        "source_dataset": "fixture",
        "source_record_id": "r1",
        "language": "en",
        "task": NTruthTask.COUNT_EXTRACTION,
        "tasks": (NTruthTask.COUNT_EXTRACTION,),
        "task_stage": TaskStage.P0,
        "origin": DataOrigin.SYNTHETIC,
        "license": LICENSE,
        "eligibility": Eligibility(training_eligible=True),
        "input_text": "n = 8 wells.",
        "target": {"counts": [{"value": 8}]},
    }
    payload.update(overrides)
    return CanonicalRecord.model_validate(payload)


def test_final_verdicts_are_rejected_as_targets() -> None:
    assert forbidden_target_paths({"a": [{"n_independent": 3}]}) == ["$.a[0].n_independent"]
    with pytest.raises(ValidationError, match="verdetti riservati"):
        _record(target={"experimental_unit": "Animal"})
    # Solo gli esperimenti diagnostici isolati possono contenerli.
    _record(target={"experimental_unit": "Animal"}, task_stage=TaskStage.DIAGNOSTIC)


def test_training_requires_an_adjudicated_license() -> None:
    undecided = LicenseDecision(license_id="unknown", decision_basis="non aggiudicata")
    with pytest.raises(ValidationError, match="licenza"):
        _record(license=undecided)
    _record(license=undecided, eligibility=Eligibility(training_eligible=False))


def test_task_stage_must_match_the_taxonomy() -> None:
    with pytest.raises(ValidationError, match="incoerente"):
        _record(task_stage=TaskStage.P1)


def test_seal_hashes_the_content() -> None:
    first, second = seal(_record()), seal(_record(input_text="n = 9 wells."))
    assert first.record_sha256 and first.record_sha256 != second.record_sha256
    assert seal(_record()).record_sha256 == first.record_sha256


def test_adapters_never_promote_eligibility() -> None:
    public = {
        "record_id": "x",
        "source": {"dataset": "PreClinIE", "document_id": "doc", "version": "v"},
        "split": {"name": "train", "group_id": "pub-1"},
        "eligibility": {"training_eligible": False, "evaluation_eligible": False},
        "payload": {"tokens": ["Mice", "were", "randomized"], "entity_tags": ["O", "O", "B-rand"]},
        "forbidden_targets": ["experimental_unit"],
    }
    record = from_processed_public(public, {"license": "MIT", "model_use_status": "BLOCKED"})
    assert not record.eligibility.training_eligible
    assert record.license.training_allowed is None
    assert record.groups.study_family_id == "pub-1"
    b4 = from_b4_case(
        {"case_id": "c1", "kind": "contradiction", "split": "eval", "source_text": "t", "gold": {}}
    )
    assert not b4.eligibility.training_eligible and b4.eligibility.evaluation_eligible


def test_p0_records_keep_the_graph_as_study_family() -> None:
    record = from_p0_alpha(
        {
            "record_id": "train-1",
            "task": "TASK_ENTITY_COUNT",
            "graph_hash": "abc",
            "family_id": "fam-count_unknown",
            "split": "train",
            "training_eligible": True,
            "evaluation_eligible": True,
            "source_text": "Mice were used; the number was not reported.",
            "target": {"counts": [{"quantifier": "NOT_REPORTED", "value": None}]},
            "messages": [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "u"},
                {"role": "assistant", "content": "a"},
            ],
        }
    )
    assert record.groups.study_family_id == "graph:abc"
    assert record.tasks[:2] == (NTruthTask.ENTITY_EXTRACTION, NTruthTask.COUNT_EXTRACTION)
    assert [m["role"] for m in record.metadata["messages"]] == ["system", "user"]
    assert "unknown" in {family.value for family in record.error_families}


def _row(sample: str, text: str, split: str = "train", **groups: str) -> AuditRow:
    return AuditRow(
        sample_id=sample, source="t", split=split, text=text, target_hash="h", groups=groups
    )


def test_exact_duplicates_ignore_case_and_spacing() -> None:
    rows = [_row("a", "Cells were  plated."), _row("b", "cells were plated."), _row("c", "Other.")]
    assert list(exact_duplicates(rows).values()) == [["a", "b"]]


def test_minhash_finds_near_duplicates_but_not_unrelated_texts() -> None:
    base = (
        "Primary cortical neurons were isolated from embryonic day eighteen rat pups and "
        "plated on coated coverslips at a density of fifty thousand cells per well before "
        "treatment with the compound or vehicle for twenty four hours"
    )
    texts = [base, base.replace("twenty four", "forty eight"), "An unrelated sentence about cages."]
    pairs, _ = near_duplicate_pairs(minhash_signatures(texts), threshold=0.7)
    assert [(left, right) for left, right, _ in pairs] == [(0, 1)]


def test_template_signature_exposes_renders_of_the_same_skeleton() -> None:
    assert template_signature("n = 8 wells were used.") == template_signature(
        "n = 12 mice were used."
    )
    assert template_signature("n = 8 wells were used.") != template_signature("Wells were pooled.")


def test_family_leakage_across_splits_is_reported() -> None:
    rows = [
        _row("a", "x", "train", study_family_id="paper-1"),
        _row("b", "y", "test", study_family_id="paper-1"),
        _row("c", "z", "test", study_family_id="paper-2"),
    ]
    report = cross_split_group_leakage(rows)["study_family_id"]
    assert report["families_in_multiple_splits"] == 1
    assert report["records_in_leaking_families"] == 2


def test_ngram_contamination_with_evaluation_texts() -> None:
    evaluation = "the abstract reports twenty mice per group while the methods report eighteen mice per group in total"
    rows = [
        _row("leak", f"Note: {evaluation}."),
        _row("clean", "Cells were counted in ten fields."),
    ]
    assert ngram_contamination(rows, {"b4:x": evaluation}) == {"leak": ["b4:x"]}


def test_language_guess() -> None:
    assert guess_language("The mice were housed in cages with food and water.") == "en"
    assert (
        guess_language("I topi sono stati stabulati nella gabbia con cibo e acqua per ogni gruppo.")
        == "it"
    )
