#!/usr/bin/env python3
"""Controlla il file di un lotto annotato: copertura, formato e validatori fail-closed.

Lo usano gli annotatori (e l'adjudicator) prima di consegnare, per correggere gli
errori di copiatura. Non confronta mai con l'altra passata.

- Passata (``--pass pass-a``): ogni passaggio del lotto una e una sola volta, con i
  quattro task annotati o messi in ``skip``.
- Adjudication (``--pass adjudication --partial``): ogni task conteso in
  ``disputes/<lotto>.jsonl`` risolto o messo in ``skip``.
- Correzioni del controllo di qualita (``--pass review --corrections``): solo i
  task corretti, ciascuno valido; nessun obbligo di copertura.
- ``--stages`` (linee guida v1.3): ogni conteggio deve avere la fase ``stage``.
- ``--allow-missing``: passata a pezzi (piu annotatori in sequenza sullo stesso
  file): i passaggi non ancora annotati non sono errori, le righe presenti devono
  avere tutti i task e stare nell'ordine del lotto.

Uso:
  uv run python training/silver/check_batch.py --dir <cartella silver> --pass pass-a \\
      --batch batch-001
Esce con 1 se ci sono errori; l'ultima riga e ``OK`` oppure ``ERRORS <n>``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ntruth.training.silver_methods import SILVER_TASKS, validate_annotation


def read_lines(path: Path) -> list[str]:
    return [x for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--pass", dest="pass_name", required=True)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--partial", action="store_true", help="adjudication: solo i contesi")
    parser.add_argument(
        "--corrections", action="store_true", help="revisione: solo i task corretti"
    )
    parser.add_argument(
        "--stages", action="store_true", help="v1.3: ogni conteggio con la sua fase"
    )
    parser.add_argument(
        "--allow-missing", action="store_true", help="passata a pezzi: copertura non richiesta"
    )
    args = parser.parse_args()

    batch = {
        row["passage_id"]: row["text"]
        for row in map(json.loads, read_lines(args.dir / "batches" / f"{args.batch}.jsonl"))
    }
    path = args.dir / "annotations" / args.pass_name / f"{args.batch}.jsonl"
    problems: list[str] = []
    if not path.is_file():
        print(f"manca {path}\nERRORS 1")
        return 1
    rows: dict[str, dict[str, Any]] = {}
    for number, line in enumerate(read_lines(path), start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"riga {number}: JSON non valido ({exc.msg})")
            continue
        pid = row.get("passage_id")
        if pid not in batch:
            problems.append(f"riga {number}: passage_id fuori dal lotto {pid!r}")
        elif pid in rows:
            problems.append(f"riga {number}: {pid} ripetuto")
        else:
            rows[pid] = row

    if args.corrections:
        for pid, row in sorted(rows.items()):
            if not {t for t in SILVER_TASKS if t in row} | set(row.get("skip") or {}):
                problems.append(f"{pid}: nessun task corretto")
    elif args.partial:
        disputes = [
            json.loads(x) for x in read_lines(args.dir / "disputes" / f"{args.batch}.jsonl")
        ]
        wanted: dict[str, set[str]] = {}
        for dispute in disputes:
            wanted.setdefault(dispute["passage_id"], set()).add(dispute["task"])
        for pid, tasks in sorted(wanted.items()):
            row = rows.get(pid)
            if row is None:
                problems.append(f"{pid}: manca la risposta per {sorted(tasks)}")
                continue
            given = {t for t in SILVER_TASKS if t in row} | set(row.get("skip") or {})
            if tasks - given:
                problems.append(f"{pid}: task contesi senza risposta {sorted(tasks - given)}")
        for pid in sorted(set(rows) - set(wanted)):
            problems.append(f"{pid}: nessun task conteso per questo passaggio")
    elif args.allow_missing:
        order = [pid for pid in batch if pid in rows]
        if list(rows) != order:
            problems.append("righe non nell'ordine del lotto")
    else:
        for pid in sorted(set(batch) - set(rows)):
            problems.append(f"{pid}: passaggio non annotato")

    for pid, row in sorted(rows.items()):
        _, report = validate_annotation(
            batch[pid], row, require_all=not (args.partial or args.corrections)
        )
        problems += [f"{pid}: {error}" for error in report.errors]
        counts = row.get("counts")
        if args.stages and isinstance(counts, list):
            unstaged = sum(1 for c in counts if not isinstance(c, dict) or "stage" not in c)
            if unstaged:
                problems.append(f"{pid}: {unstaged} conteggi senza stage (v1.3)")

    for problem in problems:
        print(problem)
    print("OK" if not problems else f"ERRORS {len(problems)}")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
