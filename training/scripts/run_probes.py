#!/usr/bin/env python3
"""Esegue le sonde a coppie minime su un modello MLX (base o con adapter).

Per ogni sonda il modello legge una frase e sceglie un'etichetta chiusa per il
campo decisivo. La metrica principale e l'accuratezza per coppia: una coppia
conta solo se entrambi i lati sono corretti, perche i due testi differiscono per
un dettaglio e un modello che risponde uguale ai due lati non vede la
differenza (``same_answer_pair_rate``).

E un diagnostico dei confini decisionali, non una valutazione del formato del
parser: il prompt e a etichetta singola e resta identico tra base e adapter.

Uso:
  uv run python training/scripts/build_probes.py
  uv run python training/scripts/run_probes.py --model models/local/minicpm5-2b-4bit \\
    --probes local-data/pipeline/evaluation/contrast_probes.jsonl \\
    --out local-data/pipeline/evaluation/probes-minicpm5-2b-base.json
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

SYSTEM_PROMPT = (
    "You are the local N-Truth candidate-fact parser. Read one sentence from the Methods "
    "of a study and answer the question with exactly one label from the list. "
    "Output only the label."
)

#: Domanda e etichette ammesse per ogni campo decisivo (ordine fisso).
FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "factor_role": (
        "Is the compared factor assigned by the experimenter or an intrinsic property "
        "of the units?",
        ("ASSIGNED_INTERVENTION", "INTRINSIC_ATTRIBUTE", "UNKNOWN"),
    ),
    "application_unit_candidate": (
        "To which unit was the treatment physically applied?",
        ("Animal", "Cage", "CellCulture", "Well", "HumanDonor", "UNKNOWN"),
    ),
    "blinding_status": (
        "What does the sentence say about blinding of the outcome assessors?",
        ("PRESENT", "ABSENT_EXPLICIT", "NOT_REPORTED"),
    ),
    "group_size_status": (
        "What is the status of the group size?",
        ("REPORTED", "NOT_REPORTED", "CONFLICTING"),
    ),
    "count_kind": (
        "Does the main count refer to experimental units or to measurements?",
        ("UNIT_COUNT", "MEASUREMENT_COUNT"),
    ),
    "count_lifecycle": (
        "At which stage of the study is the count reported?",
        ("PLANNED", "ALLOCATED", "ANALYZED"),
    ),
    "source_independence_evidence": (
        "Do the samples come from the same biological source or from distinct sources?",
        ("SHARED_SOURCE", "DISTINCT_SOURCES", "NOT_REPORTED"),
    ),
}


def build_messages(probe: dict[str, Any]) -> list[dict[str, str]]:
    question, labels = FIELDS[probe["decisive_field"]]
    user = f"Sentence: {probe['text']}\nQuestion: {question}\nLabels: {' | '.join(labels)}"
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def parse_label(raw: str, labels: tuple[str, ...]) -> str | None:
    """Prima etichetta ammessa che compare come parola intera; la piu lunga vince a parita."""
    found = []
    for label in labels:
        match = re.search(rf"(?<![A-Za-z_]){re.escape(label)}(?![A-Za-z_])", raw)
        if match:
            found.append((match.start(), -len(label), label))
    return min(found)[2] if found else None


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    by_pair: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in results:
        by_pair[row["pair_id"]].append(row)
    families: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for rows in by_pair.values():
        family = families[rows[0]["family"]]
        family["pairs"] += 1
        family["pairs_correct"] += all(row["correct"] for row in rows)
        family["same_answer"] += len({row["answer"] for row in rows}) == 1
    pairs = len(by_pair)
    return {
        "probes": len(results),
        "label_accuracy": sum(row["correct"] for row in results) / len(results),
        "invalid_rate": sum(row["answer"] is None for row in results) / len(results),
        "pairs": pairs,
        "pair_accuracy": sum(f["pairs_correct"] for f in families.values()) / pairs,
        "same_answer_pair_rate": sum(f["same_answer"] for f in families.values()) / pairs,
        "families": {name: dict(counts) for name, counts in sorted(families.items())},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, default=None)
    parser.add_argument("--probes", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-tokens", type=int, default=16)
    args = parser.parse_args()

    from mlx_lm import load
    from mlx_lm.generate import batch_generate

    loaded = load(str(args.model), adapter_path=str(args.adapter) if args.adapter else None)
    model, tokenizer = loaded[0], loaded[1]
    with args.probes.open(encoding="utf-8") as reader:
        probes = [json.loads(line) for line in reader if line.strip()]
    prompts = [
        tokenizer.apply_chat_template(
            build_messages(probe), add_generation_prompt=True, enable_thinking=False
        )
        for probe in probes
    ]
    started = time.perf_counter()
    texts = batch_generate(model, tokenizer, prompts, max_tokens=args.max_tokens).texts
    elapsed = time.perf_counter() - started
    results = []
    for probe, raw in zip(probes, texts, strict=True):
        answer = parse_label(raw, FIELDS[probe["decisive_field"]][1])
        results.append(
            {
                "probe_id": probe["probe_id"],
                "pair_id": probe["pair_id"],
                "family": probe["family"],
                "expected": probe["expected"],
                "answer": answer,
                "correct": answer == probe["expected"],
                "raw": raw,
            }
        )
    summary = summarize(results)
    report = {
        "schema_version": "ntruth-contrast-probe-run/1.0.0",
        "model": str(args.model),
        "adapter": str(args.adapter) if args.adapter else None,
        "decoding": {"sampler": "greedy", "thinking": False, "max_tokens": args.max_tokens},
        "seconds": elapsed,
        "summary": summary,
        "results": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "families"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
