#!/usr/bin/env python3
"""Coppie di preferenza (DPO/ORPO) e righe KTO dai record canonici P0.

Train: solo record addestrabili dello split ``train``. Dev: record di
validazione, solo per valutare l'ottimizzazione delle preferenze (mai per
addestrare). Un tetto per operatore evita che un errore facile (il verdetto
aggiunto) domini la loss.

Output in ``local-data/pipeline/preference/``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.preference_pairs import (  # noqa: E402
    PreferencePair,
    build_pairs,
    to_dpo_row,
    to_kto_rows,
)


def capped(pairs: list[PreferencePair], cap: int, seed: int) -> list[PreferencePair]:
    by_operator: dict[str, list[PreferencePair]] = defaultdict(list)
    for pair in pairs:
        by_operator[pair.operator].append(pair)
    rng = random.Random(seed)
    kept: list[PreferencePair] = []
    for operator in sorted(by_operator):
        items = sorted(by_operator[operator], key=lambda pair: pair.pair_id)
        rng.shuffle(items)
        kept.extend(items[:cap])
    return sorted(kept, key=lambda pair: pair.pair_id)


def write(path: Path, rows: list[dict[str, object]]) -> str:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pipeline", type=Path, default=ROOT / "local-data" / "pipeline")
    parser.add_argument("--cap-per-operator", type=int, default=300)
    parser.add_argument("--seed", type=int, default=13)
    args = parser.parse_args()
    records = [
        json.loads(line)
        for line in (args.pipeline / "canonical" / "p0-alpha.jsonl").read_text().splitlines()
    ]
    train_records = [record for record in records if record.get("source_split") == "train"]
    dev_records = [record for record in records if record.get("source_split") == "validation"]
    train = capped(build_pairs(train_records), args.cap_per_operator, args.seed)
    dev = capped(
        build_pairs(dev_records, require_training_eligible=False), args.cap_per_operator, args.seed
    )
    if {pair.group_id for pair in train} & {pair.group_id for pair in dev}:
        print("famiglie condivise tra coppie train e dev: interrotto", file=sys.stderr)
        return 1
    out = args.pipeline / "preference"
    out.mkdir(parents=True, exist_ok=True)
    hashes = {
        "dpo_train.jsonl": write(out / "dpo_train.jsonl", [to_dpo_row(pair) for pair in train]),
        "dpo_dev.jsonl": write(out / "dpo_dev.jsonl", [to_dpo_row(pair) for pair in dev]),
        "kto_train.jsonl": write(
            out / "kto_train.jsonl", [row for pair in train for row in to_kto_rows(pair)]
        ),
    }
    manifest = {
        "schema": "ntruth-preference-pairs/1.0.0",
        "origin": "synthetic_p0_alpha_unanchored",
        "use": "engineering and ablation until the synthetic factory is calibrated on real text",
        "cap_per_operator": args.cap_per_operator,
        "seed": args.seed,
        "train_pairs": dict(Counter(pair.operator for pair in train)),
        "dev_pairs": dict(Counter(pair.operator for pair in dev)),
        "outputs_sha256": hashes,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
