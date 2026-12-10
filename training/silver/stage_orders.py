#!/usr/bin/env python3
"""Fasi del ciclo di vita dei conteggi gia annotati: ordini di lavoro e controllo.

Il primo silver ha i conteggi senza fase (linee guida v1.2). La fase (v1.3,
sezione 4.1) si aggiunge senza toccare i conteggi: due passate indipendenti
danno una fase per ogni conteggio finale, nello stesso ordine, e i disaccordi
vanno in adjudication (``reconcile.py --stages``). Ogni risposta porta
l'impronta dei conteggi a cui si riferisce: se i conteggi finali cambiano, le
fasi vecchie non valgono piu.

- ``prepare``: dagli ``final.jsonl`` scrive ``stage-orders/part-NN.jsonl``
  (passaggio, testo, conteggi, impronta) per i passaggi con conteggi; per quelli
  con la lista vuota scrive direttamente la risposta ovvia (``stages: []``)
  nelle due passate, in ``annotations/stage-{a,b}/auto.jsonl``.
- ``review``: dai conteggi finali gia con fase sceglie i passaggi con almeno una
  fase fra ``--stages`` (per esempio ``analyzed treated``) e li scrive in
  ``stage-review-orders/part-NN.jsonl`` con le fasi attuali, per una revisione di
  coerenza dopo un chiarimento delle linee guida (``none`` sta per la fase vuota;
  ``--pattern`` restringe ai conteggi la cui frase contiene l'espressione);
- ``check``: controlla un file di risposte contro un ordine di lavoro
  (``--orders``) o contro le contese (``--disputes``). L'ultima riga e ``OK``
  oppure ``ERRORS <n>``.

Uso:
  uv run python training/silver/stage_orders.py prepare --dir <cartella silver> --parts 16
  uv run python training/silver/stage_orders.py check --orders <ordine> --file <risposte>
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from ntruth.training.fast_extract import COUNT_STAGES
from ntruth.training.silver_methods import counts_fingerprint


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )
    tmp.replace(path)


def prepare(directory: Path, parts: int) -> int:
    passages = {row["passage_id"]: row for row in read_jsonl(directory / "passages.jsonl")}
    orders: list[dict[str, Any]] = []
    auto: list[dict[str, Any]] = []
    for record in read_jsonl(directory / "final.jsonl"):
        if "counts" not in record:
            continue
        counts = [{k: v for k, v in c.items() if k != "stage"} for c in record["counts"]]
        sha = counts_fingerprint(counts)
        if not counts:
            auto.append({"passage_id": record["passage_id"], "counts_sha": sha, "stages": []})
            continue
        orders.append(
            {
                "passage_id": record["passage_id"],
                "text": passages[record["passage_id"]]["text"],
                "counts": counts,
                "counts_sha": sha,
            }
        )
    size = -(-len(orders) // parts)
    for index in range(parts):
        chunk = orders[index * size : (index + 1) * size]
        if chunk:
            write_jsonl(directory / "stage-orders" / f"part-{index + 1:02d}.jsonl", chunk)
    for name in ("stage-a", "stage-b"):
        write_jsonl(directory / "annotations" / name / "auto.jsonl", auto)
    print(
        json.dumps(
            {
                "passages_with_counts": len(orders),
                "counts": sum(len(o["counts"]) for o in orders),
                "empty_counts_auto": len(auto),
                "parts": -(-len(orders) // size) if orders else 0,
            }
        )
    )
    return 0


def _sentence(text: str, quote: str) -> str:
    start = text.find(quote)
    if start < 0:
        return ""
    left = max(text.rfind(". ", 0, start), text.rfind("; ", 0, start))
    right = text.find(". ", start + len(quote))
    return text[left + 1 : right if right >= 0 else len(text)]


def review(
    directory: Path,
    stages: list[str],
    parts: int,
    pattern: str | None = None,
    out_name: str = "stage-review-orders",
) -> int:
    passages = {row["passage_id"]: row for row in read_jsonl(directory / "passages.jsonl")}
    wanted = {"" if s == "none" else s for s in stages}
    regex = re.compile(pattern, re.IGNORECASE) if pattern else None
    orders: list[dict[str, Any]] = []
    for record in read_jsonl(directory / "final.jsonl"):
        counts = record.get("counts") or []
        current = [c.get("stage") for c in counts]
        if not counts or None in current or not set(current) & wanted:
            continue
        text = passages[record["passage_id"]]["text"]
        if regex is not None and not any(
            c.get("stage") in wanted and regex.search(_sentence(text, c["quote"])) for c in counts
        ):
            continue
        core = [{k: v for k, v in c.items() if k != "stage"} for c in counts]
        orders.append(
            {
                "passage_id": record["passage_id"],
                "text": passages[record["passage_id"]]["text"],
                "counts": core,
                "counts_sha": counts_fingerprint(core),
                "current_stages": current,
            }
        )
    size = -(-len(orders) // parts) if orders else 1
    for index in range(parts):
        chunk = orders[index * size : (index + 1) * size]
        if chunk:
            write_jsonl(directory / out_name / f"part-{index + 1:02d}.jsonl", chunk)
    print(json.dumps({"passages": len(orders), "parts": -(-len(orders) // size)}))
    return 0


def check(orders_path: Path | None, disputes_path: Path | None, answers: Path) -> int:
    source = orders_path or disputes_path
    assert source is not None
    wanted = {row["passage_id"]: row for row in read_jsonl(source)}
    problems: list[str] = []
    seen: set[str] = set()
    if not answers.is_file():
        print(f"manca {answers}\nERRORS 1")
        return 1
    for number, line in enumerate(answers.read_text(encoding="utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"riga {number}: JSON non valido ({exc.msg})")
            continue
        pid = row.get("passage_id")
        order = wanted.get(pid)
        if order is None:
            problems.append(f"riga {number}: passaggio fuori dall'ordine {pid!r}")
            continue
        if pid in seen:
            problems.append(f"riga {number}: {pid} ripetuto")
        seen.add(pid)
        if set(row) != {"passage_id", "counts_sha", "stages"}:
            problems.append(f"{pid}: chiavi attese passage_id, counts_sha, stages")
            continue
        if row["counts_sha"] != order["counts_sha"]:
            problems.append(f"{pid}: counts_sha diverso dall'ordine")
        stages = row["stages"]
        if not isinstance(stages, list) or len(stages) != len(order["counts"]):
            problems.append(f"{pid}: servono {len(order['counts'])} fasi, una per conteggio")
            continue
        for stage in stages:
            if stage not in ("", *COUNT_STAGES):
                problems.append(f"{pid}: fase ignota {stage!r}")
    for pid in sorted(set(wanted) - seen):
        problems.append(f"{pid}: passaggio senza risposta")
    for problem in problems:
        print(problem)
    print("OK" if not problems else f"ERRORS {len(problems)}")
    return 0 if not problems else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--dir", type=Path, required=True)
    prep.add_argument("--parts", type=int, default=16)
    rev = sub.add_parser("review")
    rev.add_argument("--dir", type=Path, required=True)
    rev.add_argument("--stages", nargs="+", required=True)
    rev.add_argument("--parts", type=int, default=5)
    rev.add_argument("--pattern", default=None, help="solo frasi dei conteggi che lo contengono")
    rev.add_argument("--out-name", default="stage-review-orders")
    chk = sub.add_parser("check")
    group = chk.add_mutually_exclusive_group(required=True)
    group.add_argument("--orders", type=Path)
    group.add_argument("--disputes", type=Path)
    chk.add_argument("--file", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        return prepare(args.dir, args.parts)
    if args.command == "review":
        return review(args.dir, args.stages, args.parts, args.pattern, args.out_name)
    return check(args.orders, args.disputes, args.file)


if __name__ == "__main__":
    raise SystemExit(main())
