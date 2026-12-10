#!/usr/bin/env python3
"""Scrive il manifest di riproducibilita di un run (vedi ``ntruth.training.run_manifest``)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.run_manifest import build_run_manifest  # noqa: E402


def load_config(path: Path) -> dict[str, Any]:
    """Config del run: JSON, oppure YAML come le config MLX-LM (``*.yaml``, ``*.yml``)."""

    text = path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(text) if path.suffix in {".yaml", ".yml"} else json.loads(text)
    if not isinstance(loaded, dict):
        raise SystemExit(f"{path}: la config non e un oggetto")
    return loaded


def model_identity(config: dict[str, Any]) -> dict[str, Any]:
    """Il modello del run: un oggetto nelle config JSON, un percorso nelle config MLX-LM."""

    model = config.get("model", {})
    return dict(model) if isinstance(model, dict) else {"path": str(model)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stage", required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--data-manifest", type=Path, action="append", default=[])
    parser.add_argument("--seed", type=int, action="append", default=[])
    parser.add_argument("--started-at", required=True, help="ISO 8601")
    parser.add_argument("--finished-at", default=None)
    parser.add_argument("--metrics", type=Path, action="append", default=[])
    parser.add_argument("--checkpoint", type=Path, action="append", default=[])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    config = load_config(args.config)
    manifest = build_run_manifest(
        repo=ROOT,
        stage=args.stage,
        config=config,
        model=model_identity(config),
        data_manifests=args.data_manifest,
        seeds=args.seed,
        started_at=datetime.fromisoformat(args.started_at).astimezone(UTC),
        finished_at=datetime.fromisoformat(args.finished_at).astimezone(UTC)
        if args.finished_at
        else None,
        metrics=args.metrics,
        checkpoints=args.checkpoint,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    print(manifest["run_id"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
