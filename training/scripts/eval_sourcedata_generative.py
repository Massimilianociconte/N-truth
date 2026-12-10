#!/usr/bin/env python3
"""Valuta MiniCPM5 (base o con adapter) su SourceData con la metrica della lane ausiliaria.

Genera la lista di menzioni, la riallinea alle parole e calcola il micro-F1
seqeval per entita e ruoli, come ``train_tokencls_v4.py``. Riporta due viste:

- ``full_text``: tutte le parole della legenda;
- ``encoder_window``: solo le parole che il classificatore della lane vedeva,
  cioe quelle il cui primo sotto-token cade nei primi ``--window`` token del
  suo tokenizer (``--window-tokenizer``). E la vista confrontabile con i
  risultati pubblicati nella lane (test 0.8207 entita, 0.7966 ruoli).

Stessa governance dell'export: metriche solo con la chiusura di licenza del
manifest ripetuta in ``--licence-closure-id``; senza, al massimo
``--format-check`` righe e nessun numero da riportare.

Uso:
  uv run python training/scripts/eval_sourcedata_generative.py \\
    --model models/local/minicpm5-2b-bf16 --adapter <run>/adapter \\
    --data-dir <export v2.0.3> --split validation \\
    --licence-closure-id LSC-SOURCEDATA-20260825 \\
    --window-tokenizer almanach/ModernBERT-bio-base --window 384 --out <run>/eval
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))
sys.path.insert(0, str(ROOT / "training" / "scripts"))

from export_sourcedata_generative import (  # noqa: E402
    SYSTEM_PROMPT,
    closure_granted,
    words_and_tags,
)

from ntruth.training.span_tags import items_to_tags, parse_items, span_report  # noqa: E402


def encoder_window(words: list[str], tokenizer: Any, window: int) -> int:
    """Numero di parole iniziali che il classificatore della lane etichettava."""
    encoding = tokenizer(words, is_split_into_words=True, truncation=True, max_length=window)
    seen = [index for index in encoding.word_ids() if index is not None]
    return max(seen) + 1 if seen else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--adapter", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--split", choices=("validation", "test"), default="validation")
    parser.add_argument("--licence-closure-id", default=None)
    parser.add_argument("--format-check", type=int, default=20)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-tokens", type=int, default=768)
    parser.add_argument("--window-tokenizer", default=None)
    parser.add_argument("--window", type=int, default=384)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    manifest = json.loads((args.data_dir / "manifest.json").read_text(encoding="utf-8"))
    full = closure_granted(manifest, args.licence_closure_id)
    limit = args.limit if full else min(args.limit or args.format_check, args.format_check)

    from mlx_lm import load
    from mlx_lm.generate import batch_generate

    loaded = load(str(args.model), adapter_path=str(args.adapter) if args.adapter else None)
    model, tokenizer = loaded[0], loaded[1]
    window_tokenizer = None
    if args.window_tokenizer:
        from transformers import AutoTokenizer

        window_tokenizer = AutoTokenizer.from_pretrained(args.window_tokenizer)

    rows = []
    with (args.data_dir / f"{args.split}.jsonl").open(encoding="utf-8") as reader:
        for line in reader:
            rows.append(json.loads(line))
            if limit is not None and len(rows) >= limit:
                break

    args.out.mkdir(parents=True, exist_ok=True)
    gold_e: list[list[str]] = []
    pred_e: list[list[str]] = []
    gold_r: list[list[str]] = []
    pred_r: list[list[str]] = []
    cut: list[int] = []
    parse_failures = unaligned = overlapping = output_tokens = 0
    started = time.perf_counter()
    with (args.out / f"predictions-{args.split}.jsonl").open("w", encoding="utf-8") as writer:
        for offset in range(0, len(rows), args.batch_size):
            batch = rows[offset : offset + args.batch_size]
            prompts = []
            for row in batch:
                words, _, _ = words_and_tags(row)
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": " ".join(words)},
                ]
                prompts.append(
                    tokenizer.apply_chat_template(
                        messages, add_generation_prompt=True, enable_thinking=False
                    )
                )
            response = batch_generate(model, tokenizer, prompts, max_tokens=args.max_tokens)
            for row, text in zip(batch, response.texts, strict=True):
                words, entity_tags, role_tags = words_and_tags(row)
                items = parse_items(text)
                if items is None:
                    parse_failures += 1
                    items = []
                alignment = items_to_tags(words, items)
                unaligned += alignment.unaligned
                overlapping += alignment.overlapping
                output_tokens += len(tokenizer.encode(text))
                gold_e.append(entity_tags)
                pred_e.append(alignment.entity_tags)
                gold_r.append(role_tags)
                pred_r.append(alignment.role_tags)
                cut.append(
                    encoder_window(words, window_tokenizer, args.window)
                    if window_tokenizer
                    else len(words)
                )
                writer.write(
                    json.dumps({"record_id": row.get("record_id"), "raw": text}, ensure_ascii=False)
                    + "\n"
                )
            print(f"{min(offset + args.batch_size, len(rows))}/{len(rows)}", flush=True)
    elapsed = time.perf_counter() - started

    def views(gold: list[list[str]], pred: list[list[str]]) -> dict[str, Any]:
        out = {"full_text": asdict(span_report(gold, pred))}
        if window_tokenizer:
            kept = [(g[:k], p[:k]) for g, p, k in zip(gold, pred, cut, strict=True) if k]
            out["encoder_window"] = asdict(span_report([g for g, _ in kept], [p for _, p in kept]))
        return out

    report = {
        "schema_version": "ntruth-aux-sourcedata-eval/1.0.0",
        "scope": "LOCAL_AUXILIARY_ENGINEERING_ONLY",
        "metrics_reportable": full,
        "licence_closure_id": args.licence_closure_id if full else None,
        "model": str(args.model),
        "adapter": str(args.adapter) if args.adapter else None,
        "split": args.split,
        "rows": len(rows),
        "window": {"tokenizer": args.window_tokenizer, "max_length": args.window},
        "entity": views(gold_e, pred_e),
        "role": views(gold_r, pred_r),
        "parse_failure_rate": parse_failures / len(rows) if rows else 0.0,
        "unaligned_mentions": unaligned,
        "overlapping_mentions": overlapping,
        "seconds": elapsed,
        "output_tokens_per_second": output_tokens / elapsed if elapsed else 0.0,
        "decoding": {"sampler": "greedy", "thinking": False, "max_tokens": args.max_tokens},
    }
    (args.out / f"metrics-{args.split}.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    summary = {view: round(report["entity"][view]["micro"]["f1"], 4) for view in report["entity"]}
    print(json.dumps({"entity_micro_f1": summary, "metrics_reportable": full}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
