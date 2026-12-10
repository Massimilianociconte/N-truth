#!/usr/bin/env python3
"""Manifest degli split: ruoli, chiavi di gruppo, verifica di leakage e hash dei membri.

Non riassegna gli split esistenti (sono decisioni gia congelate o delle fonti):
li descrive, li verifica per ogni chiave di famiglia e assegna a ogni split un
ruolo d'uso esplicito. Scrive ``local-data/pipeline/splits/SPLIT_MANIFEST.json``.

Ruoli:
- ``engineering_train`` / ``engineering_dev``: solo prove di tubatura (P0-alpha);
- ``development_eval``: sviluppo, selezione di prompt e checkpoint (B4);
- ``blocked``: split della fonte non utilizzabili finche i gate d'uso non sono chiusi;
- ``real_anchor_train``, ``real_development``, ``real_holdout``: vuoti finche non
  esistono annotazioni reali riviste (gate ``HOLD_PENDING_REAL_ANCHOR``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

ROLES = {
    ("p0-alpha", "train"): "engineering_train",
    ("p0-alpha", "validation"): "engineering_dev",
    ("b4-constrained-dev", "eval"): "development_eval",
    ("b4-constrained-dev", "demo"): "prompt_demonstration_only",
}
NEVER_FOR = [
    "training",
    "prompt_selection",
    "mixture_tuning",
    "hyperparameter_search",
    "threshold_selection",
    "checkpoint_selection",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pipeline", type=Path, default=ROOT / "local-data" / "pipeline")
    args = parser.parse_args()
    manifest: dict[str, Any] = {
        "schema": "ntruth-split-manifest/1.0.0",
        "training_execution_gate": json.loads(
            (ROOT / "models/registry/training_program.json").read_text()
        )["training_execution_gate"],
        "test_set_never_used_for": NEVER_FOR,
        "real_splits": {
            "real_anchor_train": {"records": 0, "status": "EMPTY_PENDING_REVIEWED_ANNOTATIONS"},
            "real_development": {"records": 0, "status": "EMPTY_PENDING_REVIEWED_ANNOTATIONS"},
            "real_holdout": {"records": 0, "status": "EMPTY_PENDING_REVIEWED_ANNOTATIONS"},
            "ood_diagnostic": {"records": 0, "status": "LOCAL_REFERENCE_CASES_ONLY_NOT_GOLD"},
        },
        "sources": {},
    }
    for path in sorted((args.pipeline / "canonical").glob("*.jsonl")):
        if path.name == "rejected.jsonl":
            continue
        members: dict[str, list[str]] = defaultdict(list)
        families: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        eligible: dict[str, int] = defaultdict(int)
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                split = record.get("source_split") or "unassigned"
                members[split].append(record["sample_id"])
                eligible[split] += bool(record["eligibility"]["training_eligible"])
                for key, value in (record.get("groups") or {}).items():
                    if value:
                        families[key][value].add(split)
        name = path.stem
        leakage = {
            key: {
                "families": len(values),
                "families_in_multiple_splits": sum(len(found) > 1 for found in values.values()),
            }
            for key, values in families.items()
        }
        manifest["sources"][name] = {
            "splits": {
                split: {
                    "records": len(ids),
                    "training_eligible": eligible[split],
                    "role": ROLES.get(
                        (name, split), "blocked" if eligible[split] == 0 else "unassigned"
                    ),
                    "members_sha256": hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest(),
                }
                for split, ids in sorted(members.items())
            },
            "family_leakage": leakage,
        }
    target = args.pipeline / "splits" / "SPLIT_MANIFEST.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"scritto {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
