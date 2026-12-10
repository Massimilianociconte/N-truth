"""Banco locale dell'estrattore di testo sui Metodi annotati di PreClinIE.

Misura, sulle sezioni Metodi curate a mano:

- richiamo del numero di animali (etichetta ``animals-number``): il valore
  annotato compare fra i conteggi estratti di tipo animale;
- cecita e randomizzazione a livello di documento (etichette ``blinding`` e
  ``randomization``) contro i processi e i fattori estratti.

La randomizzazione di PreClinIE comprende anche la scelta casuale di campi o
posizioni del labirinto; l'estrattore riconosce solo quella dell'allocazione,
quindi una parte dei mancati e voluta.

Gli articoli sono divisi per hash dell'identificativo in ``dev`` e ``held``,
come per ``bench_pdf_sections.py``: si corregge guardando ``dev``. ``--out``
scrive una riga JSON per documento, senza testo.

Uso:
    uv run python scripts/bench_extraction_preclinie.py \\
        --annotations <preclinie>/data/prodigy/annotated_output/full_ner/\\
all_annotations_minimal_fixed_multi_text_tuples.csv --split held

Metodo e risultati: docs/pdf-layout.md, CHANGELOG 2026-09-29.
"""

from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages"))

_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
}
_ANIMAL_TYPES = {"Animal", "Dam", "Litter", "Cohort"}


def _number(token: str) -> int | None:
    text = token.strip().lower().replace(",", "")
    if text.isdigit():
        return int(text)
    total = 0
    for part in re.split(r"[-\s]+", text):
        if part not in _WORDS:
            return None
        total = total * 100 if part == "hundred" else total + _WORDS[part]
    return total or None


def split_of(doc_id: str) -> str:
    return "dev" if int(hashlib.sha256(doc_id.encode()).hexdigest(), 16) % 10 < 5 else "held"


def _measure(row: dict[str, str]) -> dict[str, object]:
    from ntruth.extract.text_extract import extract_from_document
    from ntruth.schemas.document import (
        DocumentIR,
        Paragraph,
        ParserStatus,
        Section,
        SectionRole,
        SourceFile,
    )

    text = row["Text"]
    annotations = ast.literal_eval(row["annotations_tuples"])
    paragraphs: list[Paragraph] = []
    cursor = 0
    for line in (part for part in text.split("\n") if part.strip()):
        start = text.find(line, cursor)
        cursor = start + len(line)
        paragraphs.append(
            Paragraph(
                id=f"p{len(paragraphs)}",
                file_id="f",
                section_id="s",
                index=len(paragraphs),
                text=line,
                start=start,
                end=cursor,
            )
        )
    section = Section(
        id="s",
        file_id="f",
        role=SectionRole.METHODS,
        title="Methods",
        index=0,
        start=0,
        end=len(text),
        paragraph_ids=tuple(p.id for p in paragraphs),
    )
    source = SourceFile(
        id="f",
        filename="methods.txt",
        relative_path="sources/methods.txt",
        media_type="text/plain",
        size_bytes=len(text),
        sha256="0" * 64,
        parser="text",
        parser_version="bench",
        status=ParserStatus.OK,
    )
    ir = DocumentIR(
        id="d",
        files=(source,),
        sections=(section,),
        paragraphs=tuple(paragraphs),
        tables=(),
        texts={"f": text},
        parser_version="bench",
    )
    result = extract_from_document(ir)
    animal_counts = {
        entity.count
        for entity in result.entities
        if entity.count is not None and str(entity.node_type) in _ANIMAL_TYPES
    } | {
        fact.value
        for fact in result.n_facts
        if fact.value is not None and str(fact.node_type) in _ANIMAL_TYPES
    }
    gold = [
        n
        for _, _, label, token in annotations
        if label == "animals-number"
        if (n := _number(token))
    ]
    kinds = {process.kind for process in result.processes}
    return {
        "doc": row["doc_id"],
        "gold_numbers": len(gold),
        "hit_numbers": sum(value in animal_counts for value in gold),
        "blinding_gold": any(label == "blinding" for _, _, label, _ in annotations),
        "blinding_found": "blinding" in kinds,
        "randomization_gold": any(label == "randomization" for _, _, label, _ in annotations),
        "randomization_found": "randomization" in kinds
        or any(factor.randomized for factor in result.factors),
    }


def _pr(results: list[dict[str, object]], key: str) -> str:
    tp = sum(bool(r[f"{key}_gold"]) and bool(r[f"{key}_found"]) for r in results)
    fp = sum(not r[f"{key}_gold"] and bool(r[f"{key}_found"]) for r in results)
    fn = sum(bool(r[f"{key}_gold"]) and not r[f"{key}_found"] for r in results)
    return f"precisione {tp / max(1, tp + fp):.3f}, richiamo {tp / max(1, tp + fn):.3f}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--split", choices=("dev", "held", "all"), default="dev")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    csv.field_size_limit(10**9)
    with args.annotations.open(encoding="utf-8", newline="") as handle:
        rows = [
            row
            for row in csv.DictReader(handle)
            if row["doc_id"].endswith("_method")
            and args.split in ("all", split_of(row["doc_id"].rsplit("_", 1)[0]))
        ]
    results = [_measure(row) for row in rows]
    gold = sum(int(r["gold_numbers"]) for r in results)  # type: ignore[call-overload]
    hits = sum(int(r["hit_numbers"]) for r in results)  # type: ignore[call-overload]
    print(f"sezioni Metodi {len(results)}")
    print(f"numero di animali: richiamo {hits / max(1, gold):.3f} ({hits}/{gold})")
    print(f"cecita: {_pr(results, 'blinding')}")
    print(f"randomizzazione: {_pr(results, 'randomization')}")
    if args.out:
        args.out.write_text(
            "".join(json.dumps(r) + "\n" for r in results), encoding="utf-8", newline="\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
