#!/usr/bin/env python3
"""Campione del silver per la revisione umana (punto aperto della determinazione D6).

Estrae un campione stratificato (per strato e split) dell'annotazione finale e lo
scrive in forma leggibile: testo del passaggio, annotazione per task, esito
(concorde o adjudicato). Il revisore segna gli errori; la precisione stimata
sul campione va nel registro di ratifica.

Uso:
  uv run python training/silver/audit_sample.py --dir <cartella silver> --size 40
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from ntruth.training.silver_methods import SILVER_TASKS


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--size", type=int, default=40)
    parser.add_argument("--seed", default="audit-20260928")
    args = parser.parse_args()

    passages = {row["passage_id"]: row for row in read_jsonl(args.dir / "passages.jsonl")}
    final = read_jsonl(args.dir / "final.jsonl")
    strata: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in final:
        passage = passages[record["passage_id"]]
        strata[f"{passage['stratum']}/{passage['split']}"].append(record)
    for items in strata.values():
        items.sort(
            key=lambda r: hashlib.sha256(f"{args.seed}:{r['passage_id']}".encode()).hexdigest()
        )
    sample: list[dict[str, Any]] = []
    index = 0
    while len(sample) < args.size and any(len(v) > index for v in strata.values()):
        for key in sorted(strata):
            if index < len(strata[key]) and len(sample) < args.size:
                sample.append(strata[key][index])
        index += 1

    out = args.dir / "audit"
    out.mkdir(exist_ok=True)
    lines = [
        "# Revisione del silver: campione",
        "",
        f"{len(sample)} passaggi su {len(final)}, stratificati per strato e split.",
        "Per ogni task: OK, oppure l'elemento sbagliato o mancante.",
        "",
    ]
    for number, record in enumerate(sample, start=1):
        passage = passages[record["passage_id"]]
        lines += [
            f"## {number}. {record['passage_id']} ({passage['stratum']}, {passage['split']})",
            "",
            f"> {passage['text']}",
            "",
        ]
        for task in SILVER_TASKS:
            if task not in record:
                continue
            how = record.get("_resolution", {}).get(task, "")
            value = json.dumps(record[task], ensure_ascii=False)
            lines += [f"**{task}** ({how}): `{value}`", "", "Esito: ", ""]
    (out / "audit-sample.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "audit-sample.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sample), encoding="utf-8"
    )
    print(json.dumps({"sample": len(sample), "final": len(final), "out": str(out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
