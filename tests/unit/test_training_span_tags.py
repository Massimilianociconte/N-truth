"""Metrica span compatibile seqeval e conversione BIO <-> lista generativa."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from ntruth.training.span_tags import (
    get_entities,
    items_to_tags,
    parse_items,
    span_report,
    tags_to_items,
)

ROOT = Path(__file__).resolve().parents[2]


def test_chunking_follows_conlleval_rules() -> None:
    # I- senza B- apre uno span; il cambio di tipo lo chiude.
    assert get_entities(["I-A", "I-A", "O", "B-B", "I-B", "I-C"]) == [
        ("A", 0, 1),
        ("B", 3, 4),
        ("C", 5, 5),
    ]
    assert get_entities(["B-A", "B-A", "I-A"]) == [("A", 0, 0), ("A", 1, 2)]
    assert get_entities(["O", "O"]) == []


def test_micro_f1_counts_exact_spans_only() -> None:
    gold = [["B-A", "I-A", "O", "B-B"], ["B-A"]]
    pred = [["B-A", "O", "O", "B-B"], ["B-A"]]
    report = span_report(gold, pred)
    assert report.micro.precision == pytest.approx(2 / 3)
    assert report.micro.recall == pytest.approx(2 / 3)
    assert report.per_type["A"].f1 == pytest.approx(0.5)
    assert report.per_type["B"].f1 == 1.0
    with pytest.raises(ValueError, match="lunghezze"):
        span_report([["O"]], [["O", "O"]])


WORDS = [
    "PK",
    "and",
    "PIPLC",
    "treated",
    "PK",
    "cells",
    "were",
    "imaged",
    "by",
    "confocal",
    "microscopy",
]
ENTITY = [
    "B-GENEPROD",
    "O",
    "B-GENEPROD",
    "O",
    "B-GENEPROD",
    "O",
    "O",
    "O",
    "O",
    "B-EXP_ASSAY",
    "I-EXP_ASSAY",
]
ROLE = ["B-CONTROLLED_VAR", "O", "B-CONTROLLED_VAR", "O", "B-MEASURED_VAR", *["O"] * 6]


def test_gold_round_trip_is_lossless() -> None:
    items = tags_to_items(WORDS, ENTITY, ROLE)
    assert items == [
        ["PK", "GENEPROD", "C"],
        ["PIPLC", "GENEPROD", "C"],
        ["PK", "GENEPROD", "M"],
        ["confocal microscopy", "EXP_ASSAY", ""],
    ]
    alignment = items_to_tags(WORDS, parse_items(json.dumps(items)) or [])
    assert alignment.entity_tags == ENTITY
    assert alignment.role_tags == ROLE
    assert alignment.unaligned == alignment.overlapping == 0


def test_repeated_mentions_follow_text_order_and_inventions_are_counted() -> None:
    # Il secondo "PK" e misurato: l'ordine decide quale occorrenza riceve il ruolo.
    items = [["PK", "GENEPROD", "C"], ["PK", "GENEPROD", "M"], ["Western blot", "EXP_ASSAY", ""]]
    alignment = items_to_tags(WORDS, items)
    assert alignment.role_tags[0] == "B-CONTROLLED_VAR"
    assert alignment.role_tags[4] == "B-MEASURED_VAR"
    assert alignment.unaligned == 1
    # Una terza menzione di "PK" non trova parole libere: e una sovrapposizione.
    assert items_to_tags(WORDS, [["PK", "GENEPROD", ""]] * 3).overlapping == 1


def test_parse_items_tolerates_noise_but_rejects_non_lists() -> None:
    assert parse_items('Answer: [["PK","GENEPROD","C"],["x"]] done') == [
        ["PK", "GENEPROD", "C"],
        ["x", "", ""],
    ]
    assert parse_items("[]") == []
    assert parse_items('{"entities": 1}') is None
    assert parse_items("[unclosed") is None


def _exporter():  # type: ignore[no-untyped-def]
    path = ROOT / "training" / "scripts" / "export_sourcedata_generative.py"
    spec = importlib.util.spec_from_file_location("export_sourcedata_generative", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_export_requires_the_manifest_licence_closure() -> None:
    exporter = _exporter()
    assert not exporter.closure_granted({"licence_closure_id": "LSC-X"}, None)
    assert exporter.closure_granted({"licence_closure_id": "LSC-X"}, "LSC-X")
    with pytest.raises(SystemExit, match="diversa"):
        exporter.closure_granted({}, "LSC-X")


def test_export_writes_only_a_format_sample_without_closure(tmp_path: Path) -> None:
    exporter = _exporter()
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.json").write_text("{}")
    row = {
        "record_id": "r",
        "payload": {"tokens": WORDS, "entity_labels": ENTITY, "role_labels": ROLE},
    }
    for split in ("train", "validation", "test"):
        (data / f"{split}.jsonl").write_text((json.dumps(row) + "\n") * 5)
    out = tmp_path / "out"
    argv = ["x", "--data-dir", str(data), "--out", str(out), "--format-check", "2"]
    old, sys.argv = sys.argv, argv
    try:
        assert exporter.main() == 0
    finally:
        sys.argv = old
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["format_check_only"] is True
    assert manifest["rows"] == {"train": 2, "valid": 2, "test": 2}
    first = json.loads((out / "train.jsonl").read_text().splitlines()[0])
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant"]
    assert json.loads(first["messages"][-1]["content"])[0] == ["PK", "GENEPROD", "C"]
