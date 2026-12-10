#!/usr/bin/env python3
"""Linee guida v1.4 sui silver gia annotati: ordini di lavoro, controllo e unione.

Le regole meccaniche della v1.4 sono applicate dal codice (``reconcile.py
--normalize``). Le altre chiedono di rileggere il passaggio e passano da una
revisione doppia mirata, con lo stesso schema delle passate: due risposte
indipendenti per ordine, confronto dopo normalizzazione, adjudication dei
disaccordi. Il risultato e un giro di revisione (``annotations/review-v14-<tipo>``,
``review-v15-*`` per i giri successivi, vedi ``review_folder``) che ``reconcile.py``
applica per ultimo.

Tipi di ordine (``--kind``):

- ``counts``: passaggi senza il task dei conteggi nel finale (saltato, per lo piu
  perche l'unita non era detta): il task intero, con fase e unita ``""`` quando
  il passaggio non dice che cosa e contato (v1.4 sezione 4);
- ``relations``: passaggi con le parole di legame nuove della v1.4, dati trattati
  come materiale o strumenti usati come contenitori (sezione 5);
- ``units``: passaggi con dataset, materiale preparato in laboratorio chiamato
  campione, camere di strumenti, oppure una forma tipizzata contro la
  maggioranza dei due silver (sezione 3);
- ``stages``: conteggi le cui fasi toccano le tre regole nuove della sezione 4.1;
- ``relations2``: secondo giro sulle relazioni gia decise, per i legami chiariti a
  revisione avviata ("for/in each", "assigned/transferred to" un contenitore,
  "removed from": un organismo tolto da un contenitore e ``nested_in``). La
  seconda passata legge solo gli ordini in cui la prima cambia il valore
  (``second``); dove la prima lo conferma, vale come accordo;
- ``consistency-counts``, ``consistency-relations``, ``consistency-units``:
  passaggi di tutti gli split toccati dai chiarimenti v1.5
  (``consistency_candidates.py``, ``--candidates``);
- ``audit-counts``, ``audit-relations``, ``audit-units``: esempi di training in cui
  l'adapter e l'etichetta divergono (``noise_audit.py``, ``--candidates``).

``--candidates`` si ripete e gli indizi dello stesso passaggio si sommano. I tipi
``consistency-*`` e ``audit-*`` hanno la seconda passata condizionata di
``relations2``.

Comandi:

- ``prepare``: scrive ``v14-orders/<tipo>/part-NN.jsonl`` (passaggio, testo, task,
  valore attuale, indizi che hanno scelto il passaggio);
- ``check``: controlla un file di risposte contro il suo ordine (``OK`` o
  ``ERRORS <n>`` nell'ultima riga);
- ``merge``: confronta le due passate (``annotations/v14-<tipo>-a`` e ``-b``),
  scrive le contese in ``v14-disputes/<tipo>/`` e le risposte concordi o
  adjudicate (``annotations/v14-<tipo>-adj``) nel giro di revisione.

Uso:
  uv run python training/silver/v14_orders.py prepare --dir <silver> --kind counts --size 10
  uv run python training/silver/v14_orders.py check --dir <silver> --kind counts \
      --pass v14-counts-a --part part-01
  uv run python training/silver/v14_orders.py merge --dir <silver> --kind counts
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from ntruth.training.silver_methods import (
    _fold,
    comparable,
    unit_spans,
    validate_annotation,
)

#: Tipi in cui la seconda passata legge solo gli ordini che la prima cambia: il
#: valore attuale viene gia da una revisione doppia, e confermarlo vale come accordo.
SECOND_READER = {
    "relations2",
    "consistency-counts",
    "consistency-relations",
    "consistency-units",
    "audit-counts",
    "audit-relations",
    "audit-units",
}
KINDS = {
    "counts": "counts",
    "relations": "relations",
    "relations2": "relations",
    "units": "units",
    "stages": "counts",
    "consistency-counts": "counts",
    "consistency-relations": "relations",
    "consistency-units": "units",
    "audit-counts": "counts",
    "audit-relations": "relations",
    "audit-units": "units",
}
#: Tipi i cui ordini vengono da un file di candidati (``--candidates``).
CANDIDATE_KINDS = ("consistency-", "audit-")
#: Troncamento della risposta del modello mostrata come indizio negli ordini di audit.
AUDIT_PREDICTION_CHARS = 600


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Indizi
# ---------------------------------------------------------------------------

_LINK_CUES = {
    "to_a_container": re.compile(
        r"\bto\s+(?:a|each|one)\s+(?:cage|tank|pen|aquarium|well|dish|plate|flask|vial)s?\b",
        re.IGNORECASE,
    ),
    "consisting_of": re.compile(
        r"\b(?:consist(?:ing|ed|s)?|composed|comprised|made\s+up)\s+of\b|\bcomprising\b",
        re.IGNORECASE,
    ),
    "containing": re.compile(r"\bcontain(?:ing|ed|s)\b", re.IGNORECASE),
    "belonging_to": re.compile(r"\bbelong(?:ing|ed|s)?\s+to\b", re.IGNORECASE),
    "trailing_each": re.compile(r"\b\d+\s+[A-Za-z]+\s+each\b", re.IGNORECASE),
    "converted_into": re.compile(r"\bconverted\s+(?:in)?to\b", re.IGNORECASE),
    "excised_from": re.compile(
        r"\b(?:excised|dissected|removed|separated)\s+(?:out\s+)?(?:of|from)\b|\bout\s+of\b",
        re.IGNORECASE,
    ),
}
#: Legami che valgono solo fra due unita: servono unita da entrambi i lati.
_BETWEEN_UNITS = {"consisting_of", "containing", "belonging_to", "trailing_each"}
_DATA_WORDS = re.compile(
    r"\b(?:images?|data|datasets?|spectr\w*|recordings?|signals?|traces?|scans?|videos?|reads?)\b",
    re.IGNORECASE,
)
_INSTRUMENT_WORDS = re.compile(
    r"\b(?:ussing|recording|microscope|cytometer|reader|scanner|instrument|machine|"
    r"spectrometer|sequencer)\b",
    re.IGNORECASE,
)
_DATASET_FORMS = re.compile(r"\b(?:data\s*sets?|datasets?|recordings?|files?)\b", re.IGNORECASE)
_LAB_MATERIAL = re.compile(
    r"\b(?:fractions?|extracts?|lysates?|supernatants?|dilutions?|mix(?:es|tures?)?|eluates?)\b",
    re.IGNORECASE,
)
_GROUP_SIZE = re.compile(
    r"\bincluded\s+in\s+(?:each|every|all|the)\b[^.;]{0,30}\bgroups?\b", re.IGNORECASE
)
_HUSBANDRY = re.compile(r"\b(?:vaccinat|deworm|acclimati[sz]|quarantin)\w*", re.IGNORECASE)
_USED_FOR = re.compile(r"\bused\s+(?:for|in)\b", re.IGNORECASE)
#: Legami chiariti a revisione avviata (sezione 5): servono unita da entrambi i lati.
_LINK_CUES_2 = {
    "for_each": re.compile(r"\b(?:for|in)\s+each\b", re.IGNORECASE),
    "assigned_to": re.compile(
        r"\b(?:assigned|allocated|distributed|transferred|introduced)\s+(?:back\s+)?(?:in)?to\b",
        re.IGNORECASE,
    ),
    "removed_from": re.compile(
        r"\b(?:removed|excised|dissected|separated|taken)\s+(?:out\s+)?(?:of|from)\b"
        r"|\bout\s+of\b",
        re.IGNORECASE,
    ),
}
_ORGANISMS = {"Animal", "Dam"}
_HOLDERS = {"Cage", "Plate", "Well", "Litter", "Pool", "Batch"}


def _sentence_around(text: str, start: int, end: int) -> str:
    left = max(text.rfind(". ", 0, start), text.rfind("; ", 0, start))
    right_candidates = [i for i in (text.find(". ", end), text.find("; ", end)) if i >= 0]
    right = min(right_candidates) if right_candidates else len(text)
    return text[left + 1 : right + 1]


def _unit_positions(text: str, units: list[list[str]]) -> list[tuple[int, int, str]]:
    types = {_fold(form): kind for form, kind in units}
    return unit_spans(text, types)


def relation_cues(text: str, record: dict[str, Any]) -> list[str]:
    cues: list[str] = []
    positions = _unit_positions(text, record.get("units") or [])
    for name, pattern in _LINK_CUES.items():
        for match in pattern.finditer(text):
            if name in _BETWEEN_UNITS:
                before = any(match.start() - 60 <= e <= match.start() for _, e, _ in positions)
                after = any(match.end() <= s <= match.end() + 60 for s, _, _ in positions)
                if not (before and after):
                    continue
            cues.append(f"{name}: {match.group(0)}")
            break
    for relation, first, second in record.get("relations") or []:
        if relation == "derived_from" and _DATA_WORDS.search(first):
            cues.append(f"data_not_material: {first} <- {second}")
        if relation == "nested_in" and _INSTRUMENT_WORDS.search(second):
            cues.append(f"instrument_container: {second}")
    return cues


def relation2_cues(text: str, record: dict[str, Any]) -> list[str]:
    """Costrutti chiariti dopo le prime risposte: "for/in each", "assigned to",
    "removed from" (organismo da un contenitore e ``nested_in``)."""

    cues: list[str] = []
    positions = _unit_positions(text, record.get("units") or [])
    for name, pattern in _LINK_CUES_2.items():
        for match in pattern.finditer(text):
            before = any(match.start() - 80 <= e <= match.start() for _, e, _ in positions)
            reach = 25 if name == "for_each" else 40
            after = any(match.end() <= s <= match.end() + reach for s, _, _ in positions)
            if before and after:
                cues.append(f"{name}: {match.group(0)}")
                break
    types = {_fold(form): kind for form, kind in record.get("units") or []}
    for relation, first, second in record.get("relations") or []:
        if (
            relation == "derived_from"
            and types.get(_fold(first)) in _ORGANISMS
            and types.get(_fold(second)) in _HOLDERS
        ):
            cues.append(f"organism_from_holder: {first} <- {second}")
    return cues


def unit_cues(
    text: str, record: dict[str, Any], majority: dict[str, tuple[str, float]]
) -> list[str]:
    cues: list[str] = []
    seen: set[str] = set()
    for form, kind in record.get("units") or []:
        key = _fold(form)
        if key in seen:
            continue
        seen.add(key)
        where = re.search(rf"(?<![\w-]){re.escape(form)}(?![\w-])", text)
        start, end = (where.start(), where.end()) if where else (0, 0)
        if _DATASET_FORMS.search(form):
            cues.append(f"dataset_as_unit: {form} ({kind})")
        if kind == "PrimarySample" and _LAB_MATERIAL.search(text[max(0, start - 30) : end + 30]):
            cues.append(f"lab_material_sample: {form}")
        if kind == "Plate" and _INSTRUMENT_WORDS.search(text[max(0, start - 20) : end]):
            cues.append(f"instrument_chamber: {form}")
        usual = majority.get(key)
        if usual and usual[0] != kind:
            cues.append(f"type_minority: {form} typed {kind}, usually {usual[0]}")
    return cues


def stage_cues(text: str, record: dict[str, Any]) -> list[str]:
    cues: list[str] = []
    cursor = 0
    for count in record.get("counts") or []:
        start = text.find(count["quote"], cursor)
        if start < 0:
            start = text.find(count["quote"])
        if start < 0:
            continue
        cursor = start + 1
        sentence = _sentence_around(text, start, start + len(count["quote"]))
        stage = count.get("stage")
        if _GROUP_SIZE.search(sentence) and stage != "allocated":
            cues.append(f"group_size: {count['quote']} ({stage or 'none'})")
        if _HUSBANDRY.search(sentence) and stage == "treated":
            cues.append(f"husbandry: {count['quote']}")
        if _USED_FOR.search(sentence) and stage == "":
            cues.append(f"used_for: {count['quote']}")
    return cues


def type_majority(directories: list[Path]) -> dict[str, tuple[str, float]]:
    """Tipo di maggioranza per forma (almeno 10 occorrenze, quota almeno 0.85)."""

    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for directory in directories:
        for record in read_jsonl(directory / "final.jsonl"):
            for form, kind in record.get("units") or []:
                counts[_fold(form)][kind] += 1
    out: dict[str, tuple[str, float]] = {}
    for form, kinds in counts.items():
        total = sum(kinds.values())
        kind, top = kinds.most_common(1)[0]
        if total >= 10 and top / total >= 0.85 and len(kinds) > 1:
            out[form] = (kind, top / total)
    return out


def current_value(kind: str, record: dict[str, Any]) -> Any:
    task = KINDS[kind]
    if task == "units":
        seen: dict[str, list[str]] = {}
        for form, unit_type in record.get("units") or []:
            seen.setdefault(_fold(form), [form, unit_type])
        return list(seen.values())
    return record.get(task)


# ---------------------------------------------------------------------------
# Comandi
# ---------------------------------------------------------------------------


def _first_round(directory: Path) -> tuple[dict[str, Any], set[str]]:
    """Relazioni gia decise dal primo giro v1.4 e passaggi ancora in attesa."""

    decided: dict[str, Any] = {}
    for path in sorted((directory / "annotations" / "review-v14-relations").glob("*.jsonl")):
        for row in read_jsonl(path):
            decided[row["passage_id"]] = row["relations"]
    ordered = {
        row["passage_id"]
        for path in (directory / "v14-orders" / "relations").glob("part-*.jsonl")
        for row in read_jsonl(path)
    }
    return decided, ordered - set(decided)


def review_folder(kind: str) -> str:
    """Cartella del giro di revisione di un tipo.

    ``reconcile.py`` applica i giri in ordine di nome e l'ultimo vince: i giri v1.4,
    poi la coerenza v1.5, poi l'audit del modello, che e preparato sul finale che
    contiene gia la coerenza.
    """

    if kind.startswith("consistency-"):
        return f"review-v15-1-{kind}"
    if kind.startswith("audit-"):
        return f"review-v15-2-{kind}"
    return f"review-v14-{kind}"


def audit_cues(candidate: dict[str, Any]) -> list[str]:
    """Indizi di un candidato: disaccordo del modello, chiarimento v1.5 o entrambi."""

    cues = [f"v1.5_consistency: {candidate['cue']}"] if candidate.get("cue") else []
    if candidate.get("f1") is not None:
        prediction = str(candidate.get("prediction") or "").strip()
        if len(prediction) > AUDIT_PREDICTION_CHARS:
            prediction = prediction[:AUDIT_PREDICTION_CHARS] + " ..."
        cues += [
            f"model_disagrees: F1 {candidate['f1']:.2f} between the trained extractor and current",
            f"model_answer (often wrong, a hint only): {prediction}",
        ]
    return cues


def prepare(
    directory: Path,
    kind: str,
    size: int,
    others: list[Path],
    candidates: list[Path] | None = None,
) -> int:
    passages = {row["passage_id"]: row for row in read_jsonl(directory / "passages.jsonl")}
    final = {row["passage_id"]: row for row in read_jsonl(directory / "final.jsonl")}
    majority = type_majority([directory, *others]) if kind == "units" else {}
    decided, pending = _first_round(directory) if kind == "relations2" else ({}, set())
    audit: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if kind.startswith(CANDIDATE_KINDS):
        if not candidates:
            raise SystemExit(
                f"{kind}: indicare --candidates (noise_audit.py o consistency_candidates.py)"
            )
        for path in candidates:
            for row in read_jsonl(path):
                if row["silver"] == directory.name and row["task"] == KINDS[kind]:
                    audit[row["passage_id"]].append(row)
    orders: list[dict[str, Any]] = []
    for pid, passage in passages.items():
        record = final.get(pid)
        if record is None or pid in pending:
            # In attesa del primo giro: quei revisori lavorano gia sulle linee guida chiarite.
            continue
        if pid in decided:
            record = {**record, "relations": decided[pid]}
        text = passage["text"]
        task = KINDS[kind]
        if kind == "counts":
            if "counts" in record:
                continue
            cues = ["counts task missing from the final (skipped or invalid)"]
        elif task not in record:
            continue
        elif kind == "relations":
            cues = relation_cues(text, record)
        elif kind == "relations2":
            cues = relation2_cues(text, record)
        elif kind.startswith(CANDIDATE_KINDS):
            cues = [cue for row in audit.get(pid, []) for cue in audit_cues(row)]
        elif kind == "units":
            cues = unit_cues(text, record, majority)
        else:
            cues = stage_cues(text, record)
        if cues:
            orders.append(
                {
                    "passage_id": pid,
                    "text": text,
                    "task": task,
                    "current": None if kind == "counts" else current_value(kind, record),
                    "cues": cues,
                }
            )
    folder = directory / "v14-orders" / kind
    for index in range(0, len(orders), size):
        write_jsonl(folder / f"part-{index // size + 1:02d}.jsonl", orders[index : index + size])
    print(json.dumps({"kind": kind, "orders": len(orders), "parts": -(-len(orders) // size)}))
    return 0


def _answers(directory: Path, name: str, part: str) -> dict[str, dict[str, Any]]:
    rows = read_jsonl(directory / "annotations" / name / f"{part}.jsonl")
    return {row["passage_id"]: row for row in rows}


def _validated(text: str, task: str, row: dict[str, Any]) -> tuple[Any, list[str]]:
    """Valore validato del task (None se in skip) ed errori."""

    if task in (row.get("skip") or {}):
        return None, []
    if task not in row:
        return None, [f"{task}: assente (darlo o metterlo in skip)"]
    value, report = validate_annotation(text, {task: row[task]}, require_all=False)
    errors = list(report.errors)
    if task == "counts" and row[task] and not all("stage" in c for c in row[task]):
        errors.append("counts: ogni conteggio deve avere la fase")
    return value.get(task), errors


def _orders_path(directory: Path, kind: str, name: str, part: str, disputes: bool) -> Path:
    if disputes:
        return directory / "v14-disputes" / kind / f"{part}.jsonl"
    if kind in SECOND_READER and name == f"v14-{kind}-b":
        return directory / "v14-orders" / f"{kind}-b" / f"{part}.jsonl"
    return directory / "v14-orders" / kind / f"{part}.jsonl"


def _confirms_current(text: str, task: str, order: dict[str, Any], row: dict[str, Any]) -> bool:
    value, errors = _validated(text, task, row)
    current, _ = _validated(text, task, {task: order["current"]})
    return (
        not errors
        and value is not None
        and current is not None
        and comparable(task, value) == comparable(task, current)
    )


def second(directory: Path, kind: str, part: str) -> int:
    """Ordini della seconda passata: solo dove la prima cambia il valore gia deciso."""

    if kind not in SECOND_READER:
        raise SystemExit(f"{kind}: la seconda passata condizionata vale solo per {SECOND_READER}")
    task = KINDS[kind]
    a = _answers(directory, f"v14-{kind}-a", part)
    orders = read_jsonl(directory / "v14-orders" / kind / f"{part}.jsonl")
    if any(order["passage_id"] not in a for order in orders):
        raise SystemExit(f"{part}: la prima passata non e completa")
    chosen = [
        order
        for order in orders
        if task not in (a[order["passage_id"]].get("skip") or {})
        and not _confirms_current(order["text"], task, order, a[order["passage_id"]])
    ]
    write_jsonl(directory / "v14-orders" / f"{kind}-b" / f"{part}.jsonl", chosen)
    print(json.dumps({"kind": kind, "part": part, "orders": len(orders), "second": len(chosen)}))
    return 0


def check(directory: Path, kind: str, name: str, part: str, disputes: bool) -> int:
    orders = read_jsonl(_orders_path(directory, kind, name, part, disputes))
    rows = read_jsonl(directory / "annotations" / name / f"{part}.jsonl")
    errors: list[str] = []
    by_id = {order["passage_id"]: order for order in orders}
    seen: set[str] = set()
    for row in rows:
        pid = str(row.get("passage_id"))
        if pid not in by_id:
            errors.append(f"{pid}: non e nell'ordine")
            continue
        if pid in seen:
            errors.append(f"{pid}: risposta doppia")
        seen.add(pid)
        extra = set(row) - {"passage_id", "skip", by_id[pid]["task"]}
        if extra:
            errors.append(f"{pid}: chiavi in piu {sorted(extra)}")
        _, problems = _validated(by_id[pid]["text"], by_id[pid]["task"], row)
        errors += [f"{pid}: {p}" for p in problems]
    missing = [pid for pid in by_id if pid not in seen]
    errors += [f"{pid}: manca la risposta" for pid in missing]
    for error in errors:
        print(error)
    print("OK" if not errors else f"ERRORS {len(errors)}")
    return 0 if not errors else 1


def merge(directory: Path, kind: str) -> int:
    task = KINDS[kind]
    outcome: Counter[str] = Counter()
    for order_file in sorted((directory / "v14-orders" / kind).glob("part-*.jsonl")):
        part = order_file.stem
        a = _answers(directory, f"v14-{kind}-a", part)
        b = _answers(directory, f"v14-{kind}-b", part)
        adj = _answers(directory, f"v14-{kind}-adj", part)
        review: list[dict[str, Any]] = []
        disputes: list[dict[str, Any]] = []
        for order in read_jsonl(order_file):
            pid, text = order["passage_id"], order["text"]
            if kind in SECOND_READER and pid in a:
                if task in (a[pid].get("skip") or {}):
                    outcome["skipped"] += 1
                    continue
                if _confirms_current(text, task, order, a[pid]):
                    # La prima passata conferma il valore gia deciso: due letture concordi.
                    outcome["confirmed"] += 1
                    continue
            if pid not in a or pid not in b:
                outcome["awaiting_passes"] += 1
                continue
            value_a, errors_a = _validated(text, task, a[pid])
            value_b, errors_b = _validated(text, task, b[pid])
            skipped = task in (a[pid].get("skip") or {}) or task in (b[pid].get("skip") or {})
            if skipped:
                # Nuovo task: resta fuori. Revisione: resta il valore attuale.
                outcome["skipped"] += 1
                continue
            if (
                not errors_a
                and not errors_b
                and comparable(task, value_a) == comparable(task, value_b)
            ):
                chosen = a[pid]
                outcome["agreed"] += 1
            else:
                # Il file delle contese le elenca tutte, risolte o no: l'adjudicator
                # controlla le sue risposte contro questo elenco.
                disputes.append(
                    {
                        "passage_id": pid,
                        "text": text,
                        "task": task,
                        "current": order["current"],
                        "cues": order["cues"],
                        "pass-a": a[pid][task] if not errors_a else None,
                        "pass-b": b[pid][task] if not errors_b else None,
                    }
                )
                if pid not in adj:
                    outcome["disputed"] += 1
                    continue
                value, errors = _validated(text, task, adj[pid])
                if errors or value is None:
                    outcome["adjudication_invalid_or_skip"] += 1
                    continue
                chosen = adj[pid]
                outcome["adjudicated"] += 1
            if order["current"] is not None:
                current, _ = _validated(text, task, {task: order["current"]})
                resolved, _ = _validated(text, task, chosen)
                if current is not None and comparable(task, current) == comparable(task, resolved):
                    outcome["unchanged"] += 1
                else:
                    outcome["changed"] += 1
            review.append({"passage_id": pid, task: chosen[task]})
        write_jsonl(directory / "annotations" / review_folder(kind) / f"{part}.jsonl", review)
        if disputes:
            write_jsonl(directory / "v14-disputes" / kind / f"{part}.jsonl", disputes)
    print(json.dumps({"kind": kind, **dict(sorted(outcome.items()))}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--dir", type=Path, required=True)
    p.add_argument("--kind", choices=sorted(KINDS), required=True)
    p.add_argument("--size", type=int, default=10, help="passaggi per parte")
    p.add_argument(
        "--other",
        type=Path,
        action="append",
        default=[],
        help="altri silver per il tipo di maggioranza delle forme (solo units)",
    )
    p.add_argument(
        "--candidates",
        type=Path,
        action="append",
        default=[],
        help="candidati di noise_audit.py o consistency_candidates.py (ripetibile)",
    )
    c = sub.add_parser("check")
    c.add_argument("--dir", type=Path, required=True)
    c.add_argument("--kind", choices=sorted(KINDS), required=True)
    c.add_argument("--pass", dest="name", required=True)
    c.add_argument("--part", required=True)
    c.add_argument("--disputes", action="store_true", help="controlla contro le contese")
    m = sub.add_parser("merge")
    m.add_argument("--dir", type=Path, required=True)
    m.add_argument("--kind", choices=sorted(KINDS), required=True)
    s = sub.add_parser("second", help="ordini della seconda passata condizionata")
    s.add_argument("--dir", type=Path, required=True)
    s.add_argument("--kind", choices=sorted(SECOND_READER), required=True)
    s.add_argument("--part", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        return prepare(args.dir, args.kind, args.size, args.other, args.candidates)
    if args.command == "second":
        return second(args.dir, args.kind, args.part)
    if args.command == "check":
        return check(args.dir, args.kind, args.name, args.part, args.disputes)
    return merge(args.dir, args.kind)


if __name__ == "__main__":
    raise SystemExit(main())
