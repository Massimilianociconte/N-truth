#!/usr/bin/env python3
"""Viste SFT in formato chat (MLX-LM e TRL) dai record canonici addestrabili.

La risposta dell'assistente e il target serializzato come nella snapshot
originale (``json.dumps(target, sort_keys=True)``); la loss va applicata solo ai
token dell'assistente (``mask_prompt`` in MLX-LM, ``assistant_only_loss`` in TRL).

Due ordinamenti per l'ablazione curriculum contro mescolato:
- ``shuffled``: permutazione con seme;
- ``curriculum``: estrazione esplicita, poi relazioni, poi fattori ed endpoint.

Il campionamento per task usa la temperatura: peso proporzionale a n^T (T=1
lascia le proporzioni naturali, T<1 riequilibra i task rari) con un tetto.

Oggi l'unica fonte addestrabile e P0-alpha: le viste sono marcate
``engineering_only`` e servono a pilot di memoria, throughput e stabilita, non
a un training sostanziale (gate ``HOLD_PENDING_REAL_ANCHOR``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CURRICULUM = ("evidence_span", "entity_extraction", "explicit_relation", "factor_levels")


def chat_row(record: dict[str, Any]) -> dict[str, Any]:
    messages = list((record.get("metadata") or {}).get("messages") or ())
    answer = json.dumps(record["target"], sort_keys=True)
    return {
        "messages": [*messages, {"role": "assistant", "content": answer}],
        "sample_id": record["sample_id"],
    }


def temperature_sample(
    records: list[dict[str, Any]], temperature: float, cap: float, seed: int
) -> list[dict[str, Any]]:
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_task[record["task"]].append(record)
    weights = {task: len(items) ** temperature for task, items in by_task.items()}
    total = sum(weights.values())
    target_size = len(records)
    rng = random.Random(seed)
    sampled: list[dict[str, Any]] = []
    for task, items in sorted(by_task.items()):
        want = min(round(target_size * weights[task] / total), round(cap * len(items)))
        pool = sorted(items, key=lambda item: item["sample_id"])
        rng.shuffle(pool)
        # Il sovracampionamento ripete esempi: consentito solo fino al tetto.
        sampled.extend(pool[index % len(pool)] for index in range(want))
    return sampled


def write(path: Path, rows: list[dict[str, Any]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pipeline", type=Path, default=ROOT / "local-data" / "pipeline")
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--oversample-cap", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=13)
    args = parser.parse_args()
    records = [
        json.loads(line)
        for line in (args.pipeline / "canonical" / "p0-alpha.jsonl").read_text().splitlines()
    ]
    train = [
        r
        for r in records
        if r.get("source_split") == "train" and r["eligibility"]["training_eligible"]
    ]
    valid = [
        r
        for r in records
        if r.get("source_split") == "validation" and r["eligibility"]["evaluation_eligible"]
    ]
    if {r["groups"].get("study_family_id") for r in train} & {
        r["groups"].get("study_family_id") for r in valid
    }:
        print("stesso grafo in train e validazione: interrotto", file=sys.stderr)
        return 1
    sampled = temperature_sample(train, args.temperature, args.oversample_cap, args.seed)
    shuffled = list(sampled)
    random.Random(args.seed).shuffle(shuffled)
    order = {task: index for index, task in enumerate(CURRICULUM)}
    curriculum = sorted(sampled, key=lambda r: (order.get(r["task"], len(order)), r["sample_id"]))
    out = args.pipeline / "sft"
    hashes: dict[str, str] = {}
    for view, rows in (("shuffled", shuffled), ("curriculum", curriculum)):
        hashes[f"{view}/train.jsonl"] = write(
            out / view / "train.jsonl", [chat_row(r) for r in rows]
        )
        hashes[f"{view}/valid.jsonl"] = write(
            out / view / "valid.jsonl", [chat_row(r) for r in valid]
        )
    manifest = {
        "schema": "ntruth-sft-view/1.0.0",
        "engineering_only": True,
        "scientific_metrics_allowed": False,
        "training_execution_gate": "HOLD_PENDING_REAL_ANCHOR",
        "loss": "assistant_only",
        "temperature": args.temperature,
        "oversample_cap": args.oversample_cap,
        "seed": args.seed,
        "train_tasks": dict(Counter(r["task"] for r in sampled)),
        "valid_records": len(valid),
        "outputs_sha256": hashes,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
