"""Lane Colab: generazione PyTorch (parti pure), cartella di selezione, lane per variante."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_torch_generation_helpers_follow_mlx_lm(tmp_path: Path) -> None:
    infer = _module("torch_infer", ROOT / "training" / "colab" / "torch_infer.py")
    # Il token di stop non entra nel testo e chiude la generazione.
    assert infer.until_stop([5, 7, 1, 9], {1, 130073}) == [5, 7]
    assert infer.until_stop([5, 7], {1}) == [5, 7]
    # Dal prompt piu lungo, a parita di lunghezza nell'ordine originale.
    assert infer.length_order([[1], [1, 2, 3], [4, 5, 6], [7, 8]]) == [1, 2, 3, 0]
    # Token di stop dal config del modello, come mlx_lm.load.
    (tmp_path / "config.json").write_text(json.dumps({"eos_token_id": [130073, 1]}))
    assert infer.eos_token_ids(tmp_path, object()) == [1, 130073]
    (tmp_path / "config.json").write_text(json.dumps({}))

    class Tokenizer:
        eos_token_id = 2

    assert infer.eos_token_ids(tmp_path, Tokenizer()) == [2]


def _build(root: Path, name: str) -> Path:
    build = root / name
    (build / "eval").mkdir(parents=True)
    files = {}
    for kind in ("dev", "test"):
        path = build / "eval" / f"{kind}-wlp-events.jsonl"
        path.write_text(json.dumps({"example_id": f"{kind}:1"}) + "\n", encoding="utf-8")
        files[path.name] = {"examples": 1, "sha256": _sha(path)}
    for split in ("train.jsonl", "valid.jsonl"):
        (build / split).write_text("{}\n", encoding="utf-8")
    manifest = {
        "schema_version": "x",
        "files": {
            "train.jsonl": {"examples": 1, "sha256": _sha(build / "train.jsonl")},
            "valid.jsonl": {"examples": 1, "sha256": _sha(build / "valid.jsonl")},
            "eval": files,
        },
        "tokens": {},
        "train_by_source": {"wlp": 1, "silver_methods": 1, "silver_targeted": 1},
    }
    (build / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return build


def test_selection_folder_has_dev_files_only_and_is_reproducible(tmp_path: Path) -> None:
    build = _build(tmp_path, "build-e21")
    model = tmp_path / "model"
    model.mkdir()
    (model / "model-provenance.json").write_text("{}")
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text("{}")
    (adapter / "adapters.safetensors").write_bytes(b"weights")
    mlx = tmp_path / "mlx"
    mlx.mkdir()
    (mlx / "pred-dev-wlp-events.jsonl").write_text("{}\n")
    (mlx / "report.json").write_text("{}")
    record = tmp_path / "dur.json"
    record.write_text('{"record_id": "T"}')
    script = ROOT / "training" / "colab" / "prepare_selection.py"
    digests = []
    for _ in range(2):
        subprocess.run(
            [
                sys.executable,
                str(script),
                "--name",
                "e21",
                "--build",
                str(build),
                "--reference-run",
                "e20-base",
                "--reference-adapter",
                str(adapter),
                "--reference-mlx",
                f"build-e20={mlx}",
                "--model",
                str(model),
                "--data-use-record",
                str(record),
                "--out",
                str(tmp_path / "out"),
            ],
            check=True,
            capture_output=True,
        )
        folder = tmp_path / "out" / "selection" / "e21"
        digests.append(
            (_sha(folder / "data" / "build-e21-dev.zip"), _sha(folder / "code" / "repo.zip"))
        )
    assert digests[0] == digests[1]
    with zipfile.ZipFile(folder / "data" / "build-e21-dev.zip") as zf:
        assert sorted(zf.namelist()) == ["eval/dev-wlp-events.jsonl", "manifest.json"]
    with zipfile.ZipFile(folder / "code" / "repo.zip") as zf:
        names = set(zf.namelist())
    assert "training/scripts/eval_fast_extract.py" in names
    assert "training/colab/torch_infer.py" in names
    assert "packages/ntruth/training/fast_extract.py" in names
    assert not any("__pycache__" in n for n in names)
    manifest = json.loads((folder / "selection-manifest.json").read_text())
    assert manifest["reference"]["mlx_predictions"] == {
        "build-e20": "reference/e20-base/mlx-build-e20"
    }
    assert "reference/e20-base/adapter/adapters.safetensors" in manifest["files"]
    assert (tmp_path / "out" / "fast_extract_select_colab.ipynb").is_file()


def test_lane_per_variant_carries_every_silver_attribution(tmp_path: Path) -> None:
    pytest.importorskip("yaml")  # PyYAML non è negli extra dev/api della CI.
    build = _build(tmp_path, "build-e21")
    model = tmp_path / "model"
    model.mkdir()
    (model / "model-provenance.json").write_text(
        json.dumps({"repository": "r", "revision": "v", "weight_sha256": "w"})
    )
    fingerprint = tmp_path / "fingerprint.json"
    fingerprint.write_text(json.dumps({"examples": {"train": 1}}))
    archive = tmp_path / "archive"
    (archive / "manifests" / "licenses").mkdir(parents=True)
    (archive / "manifests" / "licenses" / "measeval_attribution_20260927.json").write_text("{}")
    attributions = []
    for version in ("v2026-09-27", "v2026-09-30"):
        folder = tmp_path / version
        folder.mkdir()
        (folder / "attribution.json").write_text("{}")
        attributions += ["--silver-attribution", str(folder / "attribution.json")]
    config = tmp_path / "e21-base.yaml"
    config.write_text("iters: 2\n")
    record = tmp_path / "dur.json"
    record.write_text("{}")
    base = [
        sys.executable,
        str(ROOT / "training" / "colab" / "prepare_lane.py"),
        "--build",
        str(build),
        "--config",
        str(config),
        "--model",
        str(model),
        "--fingerprint",
        str(fingerprint),
        "--data-use-record",
        str(record),
        "--archive",
        str(archive),
        "--out",
        str(tmp_path / "out"),
    ]
    # Due silver nel build: con una sola attribuzione il lane non si prepara.
    refused = subprocess.run([*base, *attributions[:2]], capture_output=True, text=True)
    assert refused.returncode != 0 and "silver" in refused.stderr
    # Checkpoint a meta accumulo: la replica PyTorch non li riprende, si ferma sul Mac.
    config.write_text("iters: 2\ngrad_accumulation_steps: 8\nsave_every: 2463\n")
    refused = subprocess.run([*base, *attributions], capture_output=True, text=True)
    assert refused.returncode != 0 and "save_every" in refused.stderr
    config.write_text("iters: 2\ngrad_accumulation_steps: 8\nsave_every: 2456\n")
    subprocess.run([*base, *attributions, "--variant", "e21-base"], check=True, capture_output=True)
    sha8 = json.loads((build / "manifest.json").read_text())["files"]["train.jsonl"]["sha256"][:8]
    lane = tmp_path / "out" / "lanes" / f"e21-base-{sha8}"
    manifest = json.loads((lane / "lane-manifest.json").read_text())
    assert manifest["variant"] == "e21-base" and manifest["config"] == "configs/e21-base.yaml"
    assert (lane / "metadata" / "silver-attribution-v2026-09-27.json").is_file()
    assert (lane / "metadata" / "silver-attribution-v2026-09-30.json").is_file()


def test_sweep_checkpoints_fall_on_accumulation_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("yaml")  # PyYAML non è negli extra dev/api della CI.
    path = ROOT / "training" / "scripts" / "sweep_fast_extract.py"
    spec = importlib.util.spec_from_file_location("sweep_fast_extract", path)
    assert spec is not None and spec.loader is not None
    sweep = importlib.util.module_from_spec(spec)
    # I dataclass del modulo cercano il modulo in sys.modules.
    monkeypatch.setitem(sys.modules, "sweep_fast_extract", sweep)
    spec.loader.exec_module(sweep)
    monkeypatch.setattr(sweep, "ROOT", tmp_path)
    monkeypatch.setattr(sweep, "RUNS", tmp_path / "runs")
    build = tmp_path / "build-e21"
    build.mkdir()
    (build / "manifest.json").write_text(
        json.dumps({"files": {"train.jsonl": {"examples": 19709}}}), encoding="utf-8"
    )
    config = sweep.config_for(sweep.Variant("e21-base", build, 1.0e-4, ""))
    accum = config["grad_accumulation_steps"]
    # iters // 8 = 2463 non e multiplo di 8: si arrotonda per difetto, 8 checkpoint restano.
    assert config["save_every"] == 2456 and config["save_every"] % accum == 0
    assert config["steps_per_eval"] == config["save_every"]
    assert config["iters"] // config["save_every"] == 8


def test_notebooks_compile_and_close_the_runtime() -> None:
    import ast

    for name in ("fast_extract_colab.ipynb", "fast_extract_select_colab.ipynb"):
        cells = json.loads((ROOT / "training" / "colab" / name).read_text(encoding="utf-8"))[
            "cells"
        ]
        code = ["".join(c["source"]) for c in cells if c["cell_type"] == "code"]
        # Le righe "!pip" sono comandi della shell di Colab, non Python.
        ast.parse(
            "\n".join(x for s in code for x in s.splitlines() if not x.lstrip().startswith("!"))
        )
        assert "AUTO_DISCONNECT = True" in code[0] and "runtime.unassign()" in code[0]
        # Chiude a fine lavoro e anche se il lavoro lungo si ferma.
        assert code[-1].strip() == 'close_runtime("Fatto.")'
        assert sum("if code != 0:\n    close_runtime(" in s for s in code) == 1
