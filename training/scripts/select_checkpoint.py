#!/usr/bin/env python3
"""Sceglie il checkpoint sul development set con i criteri pre-registrati.

Input: un JSON con ``base`` e ``candidates`` (metriche di sviluppo, vedi
``ntruth.training.selection.CandidateMetrics``) e i criteri in
``training/configs/selection.json``. Output: la decisione congelata con il suo
hash. Con ``--authorize-test CHECKPOINT`` registra l'unica esecuzione ammessa sul
test nel registro append-only ``local-data/pipeline/manifests/test_ledger.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.selection import (  # noqa: E402
    CandidateMetrics,
    SelectionCriteria,
    authorize_test_run,
    select_checkpoint,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("metrics", type=Path)
    parser.add_argument(
        "--criteria", type=Path, default=ROOT / "training" / "configs" / "selection.json"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--authorize-test", default=None)
    parser.add_argument(
        "--ledger",
        type=Path,
        default=ROOT / "local-data" / "pipeline" / "manifests" / "test_ledger.jsonl",
    )
    args = parser.parse_args()
    payload = json.loads(args.metrics.read_text())
    criteria_payload = json.loads(args.criteria.read_text())["criteria"]
    decision = select_checkpoint(
        CandidateMetrics(**payload["base"]),
        [CandidateMetrics(**item) for item in payload["candidates"]],
        SelectionCriteria(**criteria_payload),
    )
    record = {**asdict(decision), "decision_sha256": decision.checksum()}
    args.out.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    print(json.dumps(record, indent=1, sort_keys=True))
    if args.authorize_test:
        print(json.dumps(authorize_test_run(decision, args.authorize_test, args.ledger)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
