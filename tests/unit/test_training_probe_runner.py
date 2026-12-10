"""Runner delle sonde a coppie minime: parsing delle etichette e metriche per coppia."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from ntruth.training.contrast_probes import CONTRAST_FAMILIES, generate_probes

ROOT = Path(__file__).resolve().parents[2]


def _runner():  # type: ignore[no-untyped-def]
    path = ROOT / "training" / "scripts" / "run_probes.py"
    spec = importlib.util.spec_from_file_location("run_probes", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_every_probe_field_and_expected_label_is_askable() -> None:
    runner = _runner()
    for family in CONTRAST_FAMILIES:
        _, labels = runner.FIELDS[family.decisive_field]
        assert family.expected_a in labels and family.expected_b in labels


def test_label_parsing_respects_word_boundaries() -> None:
    runner = _runner()
    labels = ("REPORTED", "NOT_REPORTED", "CONFLICTING")
    assert runner.parse_label("NOT_REPORTED", labels) == "NOT_REPORTED"
    assert runner.parse_label("Answer: REPORTED.", labels) == "REPORTED"
    assert runner.parse_label("CONFLICTING or NOT_REPORTED", labels) == "CONFLICTING"
    assert runner.parse_label("unclear", labels) is None


def test_pair_accuracy_requires_both_sides_and_flags_identical_answers() -> None:
    runner = _runner()
    probes = [probe for probe in generate_probes() if probe.family == "planned_vs_executed"][:2]
    rows = [
        {
            "pair_id": probe.pair_id,
            "family": probe.family,
            "answer": "PLANNED",
            "correct": probe.expected == "PLANNED",
        }
        for probe in probes
    ]
    summary = runner.summarize(rows)
    assert summary["label_accuracy"] == 0.5
    assert summary["pair_accuracy"] == 0.0
    assert summary["same_answer_pair_rate"] == 1.0
