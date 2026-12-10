"""Test factory sintetica P0-alpha e anti-leakage DEV."""

from __future__ import annotations

from pathlib import Path

from ntruth.model_backends.stage_schemas import (
    CandidateRelationStage,
    EntityCountStage,
    EvidenceExtractionStage,
)
from ntruth.training.fewshot_p0_fixtures import write_fixture_suite
from ntruth.training.p0_synthetic import (
    generate_p0_alpha_records,
    quality_gate,
    write_snapshot,
)


def _dev_cases_path(tmp_path: Path) -> Path:
    """Ricostruisce la suite B4 DEV dal canone della fabbrica.

    La fabbrica riproduce byte-per-byte la suite pubblicata; il test resta
    ermetico anche in un checkout pulito senza payload tracciati.
    """

    suite = tmp_path / "fewshot-suite"
    write_fixture_suite(suite)
    return suite / "cases.jsonl"


def test_generate_small_snapshot_passes_gate(tmp_path: Path) -> None:
    records, report = generate_p0_alpha_records(
        n_train=80,
        n_val=20,
        seed=7,
        dev_cases_path=_dev_cases_path(tmp_path),
    )
    assert report["n_train"] >= 40
    assert report["n_validation"] >= 10
    gate = quality_gate(records, report)
    assert gate["error_count"] == 0
    train_f = {r["family_id"] for r in records if r["split"] == "train"}
    val_f = {r["family_id"] for r in records if r["split"] == "validation"}
    assert not (train_f & val_f)
    # targets validate
    for r in records[:10]:
        if r["task"] == "TASK_EVIDENCE":
            EvidenceExtractionStage.model_validate(r["target"])
        elif r["task"] == "TASK_ENTITY_COUNT":
            EntityCountStage.model_validate(r["target"])
        elif r["task"] == "TASK_EXPLICIT_RELATIONS":
            CandidateRelationStage.model_validate(r["target"])


def test_write_snapshot(tmp_path: Path) -> None:
    man = write_snapshot(
        tmp_path,
        n_train=60,
        n_val=15,
        seed=3,
        dev_cases_path=_dev_cases_path(tmp_path),
    )
    assert man["quality_gate"]["passed"] is True
    assert (tmp_path / "train.chat.jsonl").is_file()
    assert (tmp_path / "validation.chat.jsonl").is_file()
    assert (tmp_path / "DATASET_CARD.md").is_file()


def test_count_clause_names_the_counted_unit(tmp_path: Path) -> None:
    """Il testo e l'etichetta del conteggio devono riferirsi alla stessa unita."""

    records, _ = generate_p0_alpha_records(
        n_train=200, n_val=40, seed=3, dev_cases_path=_dev_cases_path(tmp_path)
    )
    checked = 0
    for record in records:
        if record["task"] != "TASK_ENTITY_COUNT":
            continue
        entities = {e["node_type"]: e["label"] for e in record["target"].get("entities", [])}
        for count in record["target"].get("counts", []):
            if count.get("value") is None:
                continue
            clause = f"{count['value']} {entities.get(count['unit_label'], '')}".strip()
            if count["unit_label"] in entities:
                assert clause in record["source_text"], (record["source_text"], count)
                checked += 1
    assert checked > 0


def test_generation_does_not_depend_on_the_hash_seed() -> None:
    """L'ordine delle famiglie non viene da un set: stesso seed, stesso snapshot."""

    import os
    import subprocess
    import sys

    script = (
        "import hashlib, json, sys\n"
        "from ntruth.training.p0_synthetic import generate_p0_alpha_records\n"
        "records, _ = generate_p0_alpha_records(n_train=60, n_val=20, seed=13)\n"
        "print(hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest())\n"
    )
    digests = {
        subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        ).stdout.strip()
        for seed in ("1", "2")
    }
    assert len(digests) == 1
