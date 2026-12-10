"""Manifest di riproducibilita di un run di training o di valutazione.

Registra cio che serve a ricostruire il run: commit git e stato del working tree,
modello (repository, revisione, SHA-256 dei pesi), hash dei manifest dei dati e
della configurazione, versioni dei pacchetti, piattaforma e hardware, seed,
orari, hash di metriche e checkpoint. L'identificativo del run e un hash del
contenuto, quindi due run con input identici hanno lo stesso ``run_id`` di
configurazione ma orari diversi.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

__all__ = ["KEY_PACKAGES", "build_run_manifest", "file_sha256"]

KEY_PACKAGES = (
    "mlx",
    "mlx-lm",
    "torch",
    "transformers",
    "trl",
    "peft",
    "accelerate",
    "datasets",
    "tokenizers",
    "safetensors",
    "numpy",
    "pydantic",
    "ntruth",
)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True, check=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def _package_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for name in KEY_PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def _hardware() -> dict[str, Any]:
    info: dict[str, Any] = {"machine": platform.machine(), "system": platform.system()}
    if platform.system() == "Darwin":
        for key, name in (("cpu", "machdep.cpu.brand_string"), ("memory_bytes", "hw.memsize")):
            try:
                value = subprocess.run(
                    ["sysctl", "-n", name], capture_output=True, text=True, check=True, timeout=10
                ).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                continue
            info[key] = int(value) if value.isdigit() else value
    return info


def build_run_manifest(
    *,
    repo: Path,
    stage: str,
    config: Mapping[str, Any],
    model: Mapping[str, Any],
    data_manifests: Sequence[Path],
    seeds: Sequence[int],
    started_at: datetime,
    finished_at: datetime | None = None,
    metrics: Sequence[Path] = (),
    checkpoints: Sequence[Path] = (),
) -> dict[str, Any]:
    """Manifest completo; ``run_id`` dipende solo dagli input, non dagli orari."""

    config_sha = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    data_hashes = {str(path): file_sha256(path) for path in data_manifests}
    identity = {
        "stage": stage,
        "config_sha256": config_sha,
        "model": dict(model),
        "data_manifests_sha256": data_hashes,
        "seeds": list(seeds),
        "git_commit": _git(repo, "rev-parse", "HEAD"),
    }
    run_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:20]
    status = _git(repo, "status", "--porcelain")
    return {
        "schema": "ntruth-run-manifest/1.0.0",
        "run_id": f"{stage}-{run_id}",
        **identity,
        "git_dirty": bool(status) if status is not None else None,
        "config": dict(config),
        "python": sys.version,
        "packages": _package_versions(),
        "hardware": _hardware(),
        "started_at": started_at.astimezone(UTC).isoformat(),
        "finished_at": finished_at.astimezone(UTC).isoformat() if finished_at else None,
        "metrics_sha256": {str(path): file_sha256(path) for path in metrics},
        "checkpoints_sha256": {str(path): file_sha256(path) for path in checkpoints},
    }
