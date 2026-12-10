#!/usr/bin/env python3
"""Scrive le sonde a coppie minime (set diagnostico hard-negative e di regressione).

Output: ``local-data/pipeline/evaluation/contrast_probes.jsonl`` e il manifest.
Le sonde non entrano mai nel training finche la factory non e calibrata e le
famiglie di template non sono assegnate a split disgiunti.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.contrast_probes import generate_probes  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pipeline", type=Path, default=ROOT / "local-data" / "pipeline")
    args = parser.parse_args()
    probes = list(generate_probes())
    out = args.pipeline / "evaluation"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "contrast_probes.jsonl"
    path.write_text(
        "".join(json.dumps(asdict(probe), ensure_ascii=False) + "\n" for probe in probes)
    )
    manifest = {
        "schema": "ntruth-contrast-probes/1.0.0",
        "role": "diagnostic_hard_negative_and_regression",
        "training_eligible": False,
        "probes": len(probes),
        "pairs": len({probe.pair_id for probe in probes}),
        "by_family": dict(Counter(probe.family for probe in probes)),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    (out / "contrast_probes.manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
