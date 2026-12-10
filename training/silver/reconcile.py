#!/usr/bin/env python3
"""Valida le passate di annotazione silver, misura l'accordo e produce l'annotazione finale.

Per ogni passaggio e task:

- ogni passata e validata in modo fail-closed (``silver_methods.validate_annotation``):
  un errore invalida il task in quella passata;
- se un annotatore ha saltato il task (incertezza dichiarata), il task esce;
- se le due passate valide coincidono dopo normalizzazione, il task e concorde;
- altrimenti (disaccordo, oppure una sola passata valida) va in adjudication:
  i casi aperti sono scritti in ``disputes/`` e le risposte lette da
  ``annotations/<adjudication>/``; senza risposta valida il task esce;
- per ultime valgono le correzioni del controllo di qualita
  (``annotations/<review>/``): sostituiscono il task finale anche quando le due
  passate concordavano, oppure lo tolgono se messo in ``skip``. Una correzione
  non valida toglie il task (fail-closed). Piu giri di revisione
  (``annotations/review-*``, in ordine di nome, dopo ``review``) si sommano per
  task: vale l'ultimo che lo nomina. Una correzione dei conteggi con la fase in
  ogni conteggio porta le sue fasi e non passa per ``--stages``;
- con ``--normalize`` l'annotazione finale passa per le regole deterministiche
  delle linee guida v1.3 (``silver_methods.normalize_final``): modificatori e nomi
  a due sostantivi nelle unita, contenimento detto da "per" o dalla barra,
  parametri di passo senza entita nelle quantita; v1.4: possessivi, "n = 6",
  "between", unita dopo il numero, "old" nelle eta. Ogni modifica e contata nel
  report e annotata nel record (``_normalized``), che dichiara le linee guida
  (``_guidelines``);
- con ``--stages`` le fasi del ciclo di vita dei conteggi vengono da due passate
  indipendenti (``annotations/stage-a``, ``stage-b``) piu adjudication
  (``annotations/stage-adjudication``) e si aggiungono ai conteggi finali; una
  revisione di coerenza (``annotations/stage-review``) vale per ultima.

L'accordo tra passate e misurato prima dell'adjudication. Uscite:
``final.jsonl``, ``validation_errors.jsonl``, ``reconcile_report.json``.

Uso:
  uv run python training/silver/reconcile.py --dir "$NTRUTH_DATA_ARCHIVE/processed/silver_methods/v2026-09-27"
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ntruth.training.fast_extract import COUNT_STAGES
from ntruth.training.silver_methods import (
    GUIDELINES_VERSION,
    NORMALIZATION_VERSION,
    SILVER_TASKS,
    agreement,
    counts_fingerprint,
    normalize_final,
    reconcile,
    validate_annotation,
)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def load_pass(folder: Path, only: str | None = None) -> dict[str, dict[str, Any]]:
    """Annotazioni di una passata; un passaggio annotato due volte e un errore.

    Con ``only`` legge il solo file di quel lotto: gli altri possono essere in
    scrittura da parte di altri annotatori.
    """

    out: dict[str, dict[str, Any]] = {}
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.jsonl")):
        if only is not None and path.stem != only:
            continue
        if path.name.startswith("._"):
            continue
        for row in read_jsonl(path):
            pid = row["passage_id"]
            if pid in out:
                raise SystemExit(f"{folder.name}: {pid} annotato due volte")
            out[pid] = row
    return out


def load_reviews(
    annotations: Path, first: str, only: str | None = None
) -> dict[str, dict[str, Any]]:
    """Giri di revisione in ordine (``first``, poi ``review-*``): per task vale l'ultimo.

    Ogni riga nomina solo i task che corregge (o li mette in ``skip``); i giri si
    sommano per passaggio.
    """

    folders = [annotations / first]
    folders += sorted(f for f in annotations.glob("review-*") if f.is_dir() and f.name != first)
    merged: dict[str, dict[str, Any]] = {}
    for folder in folders:
        for pid, row in load_pass(folder, only).items():
            target = merged.setdefault(pid, {"passage_id": pid})
            skips = dict(target.get("skip") or {})
            for task in SILVER_TASKS:
                if task in row:
                    target[task] = row[task]
                    skips.pop(task, None)
                if task in (row.get("skip") or {}):
                    target.pop(task, None)
                    skips[task] = row["skip"][task]
            target["skip"] = skips
    return merged


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--passes", nargs=2, default=["pass-a", "pass-b"])
    parser.add_argument("--adjudication", default="adjudication")
    parser.add_argument(
        "--review",
        default="review",
        help="correzioni del controllo di qualita, applicate dopo accordo e adjudication",
    )
    parser.add_argument(
        "--normalize",
        action="store_true",
        help=f"applica l'uniformazione deterministica ({NORMALIZATION_VERSION})",
    )
    parser.add_argument(
        "--stages",
        action="store_true",
        help="aggiunge ai conteggi le fasi del ciclo di vita (stage-a, stage-b, adjudication)",
    )
    parser.add_argument("--dispute-batch", type=int, default=20)
    parser.add_argument(
        "--only-batch",
        default=None,
        help="solo i passaggi di batches/<nome>.jsonl: scrive disputes/<nome>.jsonl e basta",
    )
    args = parser.parse_args()

    passages = {row["passage_id"]: row for row in read_jsonl(args.dir / "passages.jsonl")}
    first_name, second_name = args.passes
    first = load_pass(args.dir / "annotations" / first_name, args.only_batch)
    second = load_pass(args.dir / "annotations" / second_name, args.only_batch)
    adjudicated = load_pass(args.dir / "annotations" / args.adjudication, args.only_batch)
    reviewed = load_reviews(args.dir / "annotations", args.review, args.only_batch)
    unknown = (set(first) | set(second) | set(adjudicated) | set(reviewed)) - set(passages)
    if unknown:
        raise SystemExit(f"annotazioni per passaggi sconosciuti: {sorted(unknown)[:5]}")
    scope = set(passages)
    if args.only_batch:
        batch = read_jsonl(args.dir / "batches" / f"{args.only_batch}.jsonl")
        scope = {row["passage_id"] for row in batch}
        missing = [pid for pid in sorted(scope) if pid not in first or pid not in second]
        if missing:
            raise SystemExit(f"{args.only_batch}: passate incomplete per {missing[:5]}")

    errors: list[dict[str, Any]] = []
    scores: dict[str, list[dict[str, float]]] = defaultdict(list)
    outcome: Counter[str] = Counter()
    final: list[dict[str, Any]] = []
    disputes: list[dict[str, Any]] = []
    normalization: Counter[str] = Counter()
    stage_outcome: Counter[str] = Counter()
    stage_disputes: list[dict[str, Any]] = []
    stage_scores: list[float] = []
    stage_a = load_pass(args.dir / "annotations" / "stage-a") if args.stages else {}
    stage_b = load_pass(args.dir / "annotations" / "stage-b") if args.stages else {}
    stage_adj = load_pass(args.dir / "annotations" / "stage-adjudication") if args.stages else {}
    # Revisioni di coerenza in piu giri (stage-review, stage-review-2, ...): vale l'ultimo.
    stage_review: dict[str, dict[str, Any]] = {}
    if args.stages:
        for folder in sorted((args.dir / "annotations").glob("stage-review*")):
            stage_review.update(load_pass(folder))

    def stages_of(row: dict[str, Any] | None, counts: list[dict[str, Any]]) -> list[str] | None:
        """Fasi di una passata, una per conteggio finale; None se mancano o non valide."""

        if row is None or row.get("counts_sha") != counts_fingerprint(counts):
            return None
        values = row.get("stages")
        if not isinstance(values, list) or len(values) != len(counts):
            return None
        if any(value not in ("", *COUNT_STAGES) for value in values):
            return None
        return [str(value) for value in values]

    def add_stages(record: dict[str, Any]) -> dict[str, Any]:
        pid, counts = record["passage_id"], record["counts"]
        if record["_resolution"].get("counts") == "reviewed" and all("stage" in c for c in counts):
            # La revisione ha dato conteggi e fasi insieme (anche nessun conteggio):
            # vale per ultima.
            stage_outcome["reviewed_inline"] += 1
            return {**record, "_count_stages": True}
        a = stages_of(stage_a.get(pid), counts)
        b = stages_of(stage_b.get(pid), counts)
        if a is None or b is None:
            stage_outcome["missing_pass"] += 1
            return record
        if counts:
            stage_scores.append(sum(x == y for x, y in zip(a, b, strict=True)) / len(counts))
        chosen = a if a == b else stages_of(stage_adj.get(pid), counts)
        reviewed_stages = stages_of(stage_review.get(pid), counts)
        if pid in stage_review and reviewed_stages is None:
            stage_outcome["review_invalid"] += 1
        if chosen is not None and reviewed_stages is not None:
            # Revisione di coerenza (regole chiarite dopo le passate): vale per ultima.
            stage_outcome["reviewed_changed" if reviewed_stages != chosen else "reviewed_same"] += 1
            chosen = reviewed_stages
        if chosen is None:
            stage_outcome["awaiting_adjudication"] += 1
            stage_disputes.append(
                {
                    "passage_id": pid,
                    "text": passages[pid]["text"],
                    "counts": counts,
                    "counts_sha": counts_fingerprint(counts),
                    "stage-a": a,
                    "stage-b": b,
                }
            )
            return record
        stage_outcome["agreed" if a == b else "adjudicated"] += 1
        out = dict(record)
        out["counts"] = [{**c, "stage": value} for c, value in zip(counts, chosen, strict=True)]
        out["_count_stages"] = True
        return out

    def checked(
        name: str, pid: str, row: dict[str, Any], require_all: bool = True
    ) -> dict[str, Any]:
        value, report = validate_annotation(passages[pid]["text"], row, require_all=require_all)
        if not report.ok:
            errors.append({"pass": name, "passage_id": pid, "errors": report.errors})
        return value

    for pid in sorted(set(first) & set(second) & scope):
        a = checked(first_name, pid, first[pid])
        b = checked(second_name, pid, second[pid])
        skipped = set(first[pid].get("skip") or {}) | set(second[pid].get("skip") or {})
        for task in SILVER_TASKS:
            if task in a and task in b:
                scores[task].append(agreement(task, a[task], b[task]))
        agreed, disputed = reconcile(a, b)
        record: dict[str, Any] = {"passage_id": pid, "_resolution": {}}
        #: Riga grezza da cui viene ogni task finale (forme distinte delle unita).
        sources: dict[str, dict[str, Any]] = {}
        open_tasks: dict[str, list[Any]] = {}
        correction = reviewed.get(pid)
        corrected = {
            task
            for task in SILVER_TASKS
            if correction is not None
            and (task in correction or task in (correction.get("skip") or {}))
        }
        for task in SILVER_TASKS:
            if task in corrected:
                continue
            if task in skipped:
                outcome[f"{task}:skipped"] += 1
            elif task in agreed:
                record[task] = agreed[task]
                record["_resolution"][task] = "agreed"
                sources[task] = first[pid]
                outcome[f"{task}:agreed"] += 1
            elif task not in a and task not in b:
                outcome[f"{task}:invalid_in_both"] += 1
            else:
                # Disaccordo, oppure una sola passata valida: decide l'adjudication.
                open_tasks[task] = disputed.get(task) or [a.get(task), b.get(task)]
        if open_tasks:
            answer = adjudicated.get(pid)
            resolved = checked(args.adjudication, pid, answer, require_all=False) if answer else {}
            answer_skips = set((answer or {}).get("skip") or {})
            for task, versions in open_tasks.items():
                if task in resolved and task not in answer_skips:
                    record[task] = resolved[task]
                    record["_resolution"][task] = "adjudicated"
                    sources[task] = answer or {}
                    outcome[f"{task}:adjudicated"] += 1
                elif answer is not None:
                    outcome[f"{task}:dropped_by_adjudication"] += 1
                else:
                    outcome[f"{task}:awaiting_adjudication"] += 1
                    disputes.append(
                        {
                            "passage_id": pid,
                            "task": task,
                            "text": passages[pid]["text"],
                            first_name: versions[0],
                            second_name: versions[1],
                        }
                    )
        if correction is not None:
            fixed = checked(args.review, pid, correction, require_all=False)
            dropped = set(correction.get("skip") or {})
            for task in sorted(corrected, key=SILVER_TASKS.index):
                if task in dropped:
                    outcome[f"{task}:dropped_by_review"] += 1
                elif task in fixed:
                    record[task] = fixed[task]
                    record["_resolution"][task] = "reviewed"
                    sources[task] = correction
                    outcome[f"{task}:reviewed"] += 1
                else:
                    outcome[f"{task}:review_invalid"] += 1
        if record["_resolution"] and args.normalize:
            record, changed = normalize_final(
                passages[pid]["text"], record, sources.get("units", {}).get("units")
            )
            if changed:
                record["_normalized"] = sorted(changed)
                normalization.update(changed)
            record["_guidelines"] = GUIDELINES_VERSION
        if record["_resolution"] and args.stages and "counts" in record:
            record = add_stages(record)
        if record["_resolution"]:
            final.append(record)

    if args.only_batch:
        write_jsonl(args.dir / "disputes" / f"{args.only_batch}.jsonl", disputes)
        print(
            json.dumps(
                {
                    "batch": args.only_batch,
                    "passages": len(scope),
                    "disputes": len(disputes),
                    "passages_with_disputes": len({d["passage_id"] for d in disputes}),
                    "outcome": dict(sorted(outcome.items())),
                }
            )
        )
        return 0

    if args.stages:
        write_jsonl(args.dir / "disputes" / "stage-disputes.jsonl", stage_disputes)
    for index in range(0, len(disputes), args.dispute_batch):
        chunk = disputes[index : index + args.dispute_batch]
        write_jsonl(
            args.dir / "disputes" / f"dispute-{index // args.dispute_batch + 1:03d}.jsonl", chunk
        )
    write_jsonl(args.dir / "final.jsonl", final)
    write_jsonl(args.dir / "validation_errors.jsonl", errors)

    def summary(values: list[dict[str, float]]) -> dict[str, float]:
        if not values:
            return {"passages": 0}
        return {
            "passages": len(values),
            "mean_f1": round(sum(v["f1"] for v in values) / len(values), 4),
            "exact_rate": round(sum(v["exact"] for v in values) / len(values), 4),
        }

    split_of = {pid: row["split"] for pid, row in passages.items()}
    examples: Counter[str] = Counter()
    empty: Counter[str] = Counter()
    for record in final:
        for task in SILVER_TASKS:
            if task in record:
                examples[f"{split_of[record['passage_id']]}/{task}"] += 1
                empty[task] += not record[task]
    report = {
        "schema_version": "ntruth.silver-methods-reconcile.v1",
        "created_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "passes": {
            first_name: len(first),
            second_name: len(second),
            args.adjudication: len(adjudicated),
            args.review: len(reviewed),
        },
        "passages_selected": len(passages),
        "passages_double_annotated": len(set(first) & set(second)),
        "agreement_before_adjudication": {task: summary(scores[task]) for task in SILVER_TASKS},
        "outcome": dict(sorted(outcome.items())),
        "validation_errors": dict(Counter(e["pass"] for e in errors)),
        "disputes_open": len(disputes),
        "normalization": (
            {"version": NORMALIZATION_VERSION, "changes": dict(sorted(normalization.items()))}
            if args.normalize
            else None
        ),
        "stages": (
            {
                "outcome": dict(sorted(stage_outcome.items())),
                "agreement_per_count": round(sum(stage_scores) / len(stage_scores), 4)
                if stage_scores
                else None,
                "disputes_open": len(stage_disputes),
            }
            if args.stages
            else None
        ),
        "final_passages": len(final),
        "final_examples": dict(sorted(examples.items())),
        "empty_targets": dict(empty),
    }
    (args.dir / "reconcile_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
