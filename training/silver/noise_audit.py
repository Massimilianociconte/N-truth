#!/usr/bin/env python3
"""Audit del rumore del silver guidato dal modello: dove adapter ed etichetta divergono.

Per gli esempi di training del silver (task scelti), il modello base con l'adapter
genera la risposta in greedy e ogni esempio riceve l'F1 principale della predizione
contro l'etichetta (``fast_extract.score_example``). Gli esempi sotto la soglia sono
candidati: nulla si corregge in automatico. I candidati diventano ordini di revisione
doppia (``v14_orders.py prepare --kind audit --candidates ...``), come ogni altra
correzione del silver.

L'adapter e stato allenato anche su questi esempi: un disaccordo che resta dopo il
training segnala un'etichetta incoerente con il resto del silver o un caso difficile.
Solo lo split di training: sviluppo e test del silver non entrano.

Uso:
  uv run python training/silver/noise_audit.py --model models/local/minicpm5-2b-bf16 \\
      --adapter local-data/fast-extract/runs/e20-base/selection/selected-adapter \\
      --silver local-data/silver-methods/v2026-09-27 \\
      --silver local-data/silver-methods/v2026-09-30 \\
      --out local-data/silver-methods/noise-audit-e20
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))
sys.path.insert(0, str(ROOT / "training" / "scripts"))

from ntruth.training.fast_extract import TaskScore, score_example, spec_from_dict  # noqa: E402
from ntruth.training.silver_methods import silver_examples  # noqa: E402

#: Task del silver nell'estrattore (le unita sono il task ``entities``).
AUDIT_TASKS = ("counts", "relations", "entities")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def audit_records(directories: list[Path], tasks: tuple[str, ...]) -> list[dict[str, Any]]:
    """Esempi di training del silver per i task scelti, con la cartella di origine."""

    records: list[dict[str, Any]] = []
    for directory in directories:
        passages = read_jsonl(directory / "passages.jsonl")
        final = {row["passage_id"]: row for row in read_jsonl(directory / "final.jsonl")}
        for example in silver_examples(passages, final):
            if example.split != "train" or example.spec.task.value not in tasks:
                continue
            record = example.to_record()
            record["silver"] = directory.name
            records.append(record)
    return records


def example_f1(record: dict[str, Any], raw: str) -> float:
    score = TaskScore()
    score_example(score, spec_from_dict(record["spec"]), record["text"], record["target"], raw)
    return float(score.main.f1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--silver", type=Path, action="append", required=True)
    parser.add_argument("--tasks", nargs="*", default=list(AUDIT_TASKS), choices=AUDIT_TASKS)
    parser.add_argument("--threshold", type=float, default=0.5, help="F1 sotto cui candidare")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--limit", type=int, default=None, help="solo per prove")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    from eval_fast_extract import generate  # type: ignore[import-not-found]
    from mlx_lm import load

    records = audit_records(args.silver, tuple(args.tasks))
    if args.limit:
        records = records[: args.limit]
    loaded = load(str(args.model), adapter_path=str(args.adapter))
    model, tokenizer = loaded[0], loaded[1]
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_task[record["spec"]["task"]].append(record)
    rows: list[dict[str, Any]] = []
    for task, items in sorted(by_task.items()):
        texts = generate(model, tokenizer, items, args.batch_size, args.max_tokens)
        for record, raw in zip(items, texts, strict=True):
            rows.append(
                {
                    "silver": record["silver"],
                    "passage_id": record["example_id"].split(":", 1)[1].rsplit(":", 1)[0],
                    "task": "units" if task == "entities" else task,
                    "f1": round(example_f1(record, raw), 4),
                    "resolution": record["metadata"].get("resolution"),
                    "label": record["target"],
                    "prediction": raw,
                }
            )
        print(f"{task}: {len(items)} esempi", flush=True)
    rows.sort(key=lambda r: (r["f1"], r["silver"], r["passage_id"], r["task"]))
    candidates = [r for r in rows if r["f1"] < args.threshold]
    with (args.out / "all.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    with (args.out / "candidates.jsonl").open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in candidates)
    summary = {
        "adapter": str(args.adapter),
        "threshold": args.threshold,
        "seconds": round(time.perf_counter() - started, 1),
        "per_task": {
            task: {
                "examples": sum(r["task"] == task for r in rows),
                "mean_f1": round(
                    sum(r["f1"] for r in rows if r["task"] == task)
                    / max(1, sum(r["task"] == task for r in rows)),
                    4,
                ),
                "candidates": sum(r["task"] == task for r in candidates),
            }
            for task in sorted({r["task"] for r in rows})
        },
        "use": "candidati per la revisione doppia; nessuna correzione automatica",
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
