#!/usr/bin/env python3
"""Costruisce il livello canonico dei dati di training (sola lettura delle fonti).

Fonti: snapshot sintetica P0-alpha e casi B4 (nel repository), corpora pubblici
processati e task corpus SourceData (archivio dati locale, fuori da git).
Output in ``local-data/pipeline/`` (escluso da git):

    raw/SOURCES.json          fonti lette, con SHA-256 dei file
    canonical/<fonte>.jsonl   record canonici sigillati (record_sha256)
    canonical/rejected.jsonl  record che lo schema canonico rifiuta, con il motivo
    manifests/canonical.json  conteggi, hash degli output, versione dello schema

L'archivio si indica con ``--archive`` o con ``NTRUTH_DATA_ARCHIVE`` e deve
contenere ``manifests/datasets.json``. Nessun byte delle fonti viene modificato.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.canonical import CANONICAL_SCHEMA_VERSION, CanonicalRecord  # noqa: E402
from ntruth.training.canonical_sources import (  # noqa: E402
    from_b4_case,
    from_entity_roles,
    from_p0_alpha,
    from_processed_public,
)

PUBLIC = {
    "CRAFT": "processed/craft/v5.0.2",
    "SourceData": "processed/sourcedata/v2.0.3/multitask",
    "PreClinIE": "processed/preclinie/f38df55a28505a77d30eefb5b867bbfdcc9baf25",
    "MeasEval": "processed/measeval/1fa738b6bc9b72c84c88a80344ca3ab39a310a44",
}
ENTITY_ROLES = "task_corpora/entity_roles/sourcedata/v2.0.3"
SPLITS = ("train", "validation", "test")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, default=os.environ.get("NTRUTH_DATA_ARCHIVE"))
    parser.add_argument("--out", type=Path, default=ROOT / "local-data" / "pipeline")
    args = parser.parse_args()
    archive: Path | None = args.archive
    if archive is None or not (archive / "manifests" / "datasets.json").is_file():
        print("archivio dati non trovato: usare --archive o NTRUTH_DATA_ARCHIVE", file=sys.stderr)
        return 2
    manifest_info = json.loads((archive / "manifests" / "datasets.json").read_text())["datasets"]

    out: Path = args.out
    for sub in ("raw", "canonical", "manifests"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    jobs: list[tuple[str, Path, Callable[[dict[str, Any]], CanonicalRecord]]] = []
    for split in ("train", "validation"):
        jobs.append(("p0-alpha", ROOT / "data/training/p0-alpha" / f"{split}.jsonl", from_p0_alpha))
    jobs.append(("b4-constrained-dev", ROOT / "benchmarks/fewshot_p0/cases.jsonl", from_b4_case))
    for name, relative in PUBLIC.items():
        for split in SPLITS:
            path = archive / relative / split / "records.jsonl"
            if path.is_file():
                info = manifest_info[name]
                jobs.append(
                    (name, path, lambda record, info=info: from_processed_public(record, info))
                )
    for split in SPLITS:
        jobs.append(
            (
                "SourceData-entity-roles",
                archive / ENTITY_ROLES / f"{split}.jsonl",
                from_entity_roles,
            )
        )

    sources: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    rejected: Counter[str] = Counter()
    handles: dict[str, Any] = {}
    rejected_handle = (out / "canonical" / "rejected.jsonl").open("w", encoding="utf-8")
    try:
        for name, path, adapter in jobs:
            relative = (
                str(path.relative_to(ROOT))
                if path.is_relative_to(ROOT)
                else str(path.relative_to(archive))
            )
            sources.append(
                {
                    "source": name,
                    "path": relative,
                    "location": "repo" if path.is_relative_to(ROOT) else "archive",
                    "sha256": sha256_file(path),
                }
            )
            handle = handles.get(name)
            if handle is None:
                handle = handles[name] = (out / "canonical" / f"{name}.jsonl").open(
                    "w", encoding="utf-8"
                )
            for record in jsonl(path):
                try:
                    canonical = adapter(record)
                except (ValueError, KeyError, TypeError) as exc:
                    rejected[name] += 1
                    rejected_handle.write(
                        json.dumps(
                            {
                                "source": name,
                                "record_id": record.get("record_id") or record.get("case_id"),
                                "reason": str(exc)[:500],
                            }
                        )
                        + "\n"
                    )
                    continue
                handle.write(canonical.model_dump_json() + "\n")
                counts[name] += 1
    finally:
        for handle in handles.values():
            handle.close()
        rejected_handle.close()

    outputs = {path.name: sha256_file(path) for path in sorted((out / "canonical").glob("*.jsonl"))}
    (out / "raw" / "SOURCES.json").write_text(json.dumps(sources, indent=1) + "\n")
    (out / "manifests" / "canonical.json").write_text(
        json.dumps(
            {
                "schema_version": CANONICAL_SCHEMA_VERSION,
                "records": dict(counts),
                "rejected": dict(rejected),
                "outputs_sha256": outputs,
                "sources_sha256": {item["path"]: item["sha256"] for item in sources},
            },
            indent=1,
        )
        + "\n"
    )
    for name in sorted(set(counts) | set(rejected)):
        print(f"{name:26s} canonici {counts[name]:7d}  rifiutati {rejected[name]:6d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
