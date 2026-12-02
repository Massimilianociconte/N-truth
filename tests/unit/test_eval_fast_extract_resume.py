"""Ripresa della selezione dei checkpoint (``eval_fast_extract.py --resume``)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _module() -> ModuleType:
    path = ROOT / "training" / "scripts" / "eval_fast_extract.py"
    spec = importlib.util.spec_from_file_location("eval_fast_extract", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_report_is_reused_only_with_the_same_fingerprint(tmp_path: Path) -> None:
    module = _module()
    dev = tmp_path / "dev-wlp-entities.jsonl"
    dev.write_text('{"example_id": "x"}\n', encoding="utf-8")
    adapter = tmp_path / "ckpt"
    adapter.mkdir()
    (adapter / "adapters.safetensors").write_bytes(b"weights-1")
    args = argparse.Namespace(
        model=Path("models/local/minicpm5-2b-bf16"),
        mode="dev",
        limit=None,
        batch_size=16,
        max_tokens=1024,
        constrained=False,
    )
    target = tmp_path / "selection" / "0002281"
    target.mkdir(parents=True)
    fingerprint = module.run_fingerprint(args, adapter, [dev])
    assert module.reusable_report(target, fingerprint) is None  # nessun report
    (target / "report.json").write_text(json.dumps({"composite": 0.7}), encoding="utf-8")
    assert module.reusable_report(target, fingerprint) is None  # report senza impronta
    (target / module.FINGERPRINT).write_text(json.dumps(fingerprint), encoding="utf-8")
    assert module.reusable_report(target, fingerprint) == {"composite": 0.7}

    # Pesi, file di valutazione o impostazioni diverse: il report non vale piu.
    (adapter / "adapters.safetensors").write_bytes(b"weights-2")
    assert module.reusable_report(target, module.run_fingerprint(args, adapter, [dev])) is None
    (adapter / "adapters.safetensors").write_bytes(b"weights-1")
    dev.write_text('{"example_id": "y"}\n', encoding="utf-8")
    assert module.reusable_report(target, module.run_fingerprint(args, adapter, [dev])) is None
    dev.write_text('{"example_id": "x"}\n', encoding="utf-8")
    args.max_tokens = 512
    assert module.reusable_report(target, module.run_fingerprint(args, adapter, [dev])) is None
    args.max_tokens = 1024
    assert module.reusable_report(target, module.run_fingerprint(args, adapter, [dev])) == {
        "composite": 0.7
    }


def test_resume_is_refused_for_the_test_split(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "training" / "scripts" / "eval_fast_extract.py"),
            *("--model", "m", "--mode", "test", "--resume", "--out", str(tmp_path)),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "--resume vale solo per la valutazione dev" in result.stderr


def test_launch_skips_training_when_the_run_is_complete() -> None:
    script = (ROOT / "training" / "scripts" / "launch_fast_extract.sh").read_text()
    guard = script.index('grep -q "Saved final weights"')
    training = script.index("python -m mlx_lm lora")
    assert guard < training
    assert "--resume" in script[training:]


def test_run_manifest_reads_the_yaml_config_of_mlx_lm(tmp_path: Path) -> None:
    pytest.importorskip("yaml")  # PyYAML non è negli extra dev/api della CI.
    path = ROOT / "training" / "scripts" / "write_run_manifest.py"
    spec = importlib.util.spec_from_file_location("write_run_manifest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = tmp_path / "config.yaml"
    config.write_text("model: models/local/minicpm5-2b-bf16\niters: 10\n", encoding="utf-8")
    loaded = module.load_config(config)
    assert loaded == {"model": "models/local/minicpm5-2b-bf16", "iters": 10}
    assert module.model_identity(loaded) == {"path": "models/local/minicpm5-2b-bf16"}
    legacy = tmp_path / "config.json"
    legacy.write_text(json.dumps({"model": {"id": "m", "sha256": "x"}}), encoding="utf-8")
    assert module.model_identity(module.load_config(legacy)) == {"id": "m", "sha256": "x"}


def test_composite_real_leaves_out_the_project_cases(tmp_path: Path, monkeypatch) -> None:
    module = _module()
    spec = {"task": "relations", "relation_types": ["located_in"]}
    rows = {
        "dev-p0_synthetic-relations.jsonl": ("p0_synthetic", '[["located_in", "a", "b"]]'),
        "dev-xwlp-relations.jsonl": ("xwlp", "[]"),
    }
    files = []
    for name, (source, _) in rows.items():
        path = tmp_path / name
        record = {
            "example_id": f"{source}:1",
            "source": source,
            "spec": spec,
            "text": "a in b",
            "target": [["located_in", "a", "b"]],
        }
        path.write_text(json.dumps(record) + "\n", encoding="utf-8")
        files.append(path)
    answers = {source: raw for source, raw in rows.values()}

    class Tokenizer:
        def encode(self, text: str) -> list[int]:
            return [0] * len(text)

    def fake_generate(model, tokenizer, records, batch, cap, decoders=None):  # type: ignore[no-untyped-def]
        return [answers[r["source"]] for r in records]

    monkeypatch.setattr(module, "generate", fake_generate)
    args = argparse.Namespace(limit=None, batch_size=1, max_tokens=64)
    report = module.evaluate(None, Tokenizer(), files, args, tmp_path / "out")
    # P0 giusto, X-WLP sbagliato: il composito li media, quello reale vede solo X-WLP.
    assert report["composite"] > 0
    assert report["composite_real"] == 0
