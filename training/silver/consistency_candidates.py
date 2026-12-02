#!/usr/bin/env python3
"""Passaggi dei silver toccati dai chiarimenti v1.5, candidati alla revisione doppia.

La v1.5 fissa i casi che il terzo giro ha lasciato aperti e che gli adjudicator
hanno deciso quasi sempre nello stesso modo. Le etichette gia scritte possono
seguire la decisione opposta: questo script trova, in tutti gli split dei silver
indicati, i passaggi dove un chiarimento puo cambiare l'etichetta e li scrive nel
formato dei candidati di ``noise_audit.py``, con l'indizio al posto della risposta
del modello. Nulla si corregge in automatico: i candidati diventano ordini
``audit-*`` di ``v14_orders.py`` (``--candidates`` ripetibile).

Casi (sezioni delle linee guida):

- corsie di sequenziamento e flow cell non sono conteggi ne unita (3, 4);
- colonie di un isolato microbico non sono unita; le loro conte hanno unita ``""`` (3, 4);
- un nome descrittivo accanto a una linea nominata non e un'unita a parte (3.1);
- verbi che trasformano un materiale in un altro ("reverse transcribed into",
  "differentiated into"...) danno ``derived_from`` (5);
- coerenza fra compiti: l'unita di un conteggio diversa dal tipo che il task delle
  unita da alla stessa forma (``count-unit``; dopo una revisione delle unita).

``--rules`` sceglie i casi (tutti per default): un secondo giro usa solo le regole
nuove, perche le frasi dei casi gia rivisti restano nel testo.

Il comparatore dopo il numero ("three or more nuclei") e una regola meccanica di
``reconcile.py --normalize`` e non passa da qui.

Uso:
  uv run python training/silver/consistency_candidates.py \\
      --silver local-data/silver-methods/v2026-09-27 \\
      --silver local-data/silver-methods/v2026-09-30 \\
      --silver local-data/silver-methods/v2026-10-01 \\
      --out local-data/silver-methods/consistency-v15/candidates.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ntruth.training.silver_methods import _FIRST_NUMBER

_INSTRUMENT_PARTS = re.compile(r"\b(?:lanes?|flow[\s-]?cells?)\b", re.IGNORECASE)
_COLONY = re.compile(r"\bcolon(?:y|ies)\b", re.IGNORECASE)
_MICROBIAL = re.compile(
    r"\b(?:bacteri\w*|fung\w*|yeasts?|microb\w*|isolates?|CFUs?|E\.\s?coli|"
    r"Staphylococc\w*|Streptococc\w*|Salmonella|Pseudomonas|Bacillus|Candida|"
    r"Saccharomyces|Mycobacteri\w*|Lactobacill\w*)\b",
    re.IGNORECASE,
)
_MATERIAL_INTO = re.compile(
    r"\b(?:reverse[\s-]transcribed|fragmented|digested|dissociated|differentiated)"
    r"\s+(?:[\w-]+\s+){0,3}?into\b",
    re.IGNORECASE,
)
_CELL_LINE_WORDS = re.compile(r"cell[\s-]lines?", re.IGNORECASE)
_GAP_LINK = re.compile(r"\b(?:per|each|to|in|into|from|of|with|had|were|was)\b|/", re.IGNORECASE)
_REPLICATE_WORDS = re.compile(
    r"\b(?:duplicates?|triplicates?|quadruplicates?|replicates?|repeated|independent)\b",
    re.IGNORECASE,
)
RULES = ("lanes", "colonies", "named-line", "material-into", "count-unit")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def _forms(record: dict[str, Any]) -> dict[str, str]:
    """Forme distinte delle unita (minuscole) con il loro tipo."""

    return {str(form).lower(): str(kind) for form, kind, *_ in record.get("units") or []}


def _descriptive_noun_cues(text: str, forms: dict[str, str]) -> list[str]:
    lines = [f for f, t in forms.items() if t == "CellLine" and not _CELL_LINE_WORDS.fullmatch(f)]
    described = [
        f
        for f, t in forms.items()
        if (t == "Cell" and f != "cells") or _CELL_LINE_WORDS.fullmatch(f)
    ]
    cues: list[str] = []
    for name in lines:
        for match in re.finditer(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, re.IGNORECASE):
            before = text[max(0, match.start() - 60) : match.start()].lower()
            after = text[match.end() : match.end() + 40].lower()
            for other in described:
                if re.search(rf"{re.escape(other)}\s*\(\s*$", before) or re.match(
                    rf"\s+{re.escape(other)}\b", after
                ):
                    cues.append(
                        f"section 3.1 (v1.5): {other!r} describes the named line {name!r}; "
                        "the name is the only unit mention for those cells"
                    )
    return sorted(set(cues))


def _counted_form(quote: str, forms: dict[str, str]) -> str | None:
    """La forma contata: la prima dopo il numero, fino alla testa del gruppo nominale.

    Nessuna forma se fra il numero e la forma c'e un legame ("four per cage",
    "three to a cage") o piu di due parole ("58 had insufficient tumor tissue").
    """

    number = _FIRST_NUMBER.search(quote)
    if number is None:
        return None
    spans = sorted(
        (m.start(), -m.end(), m.end(), form)
        for form in forms
        for m in re.finditer(rf"(?<![\w-]){re.escape(form)}(?![\w-])", quote, re.IGNORECASE)
        if m.start() >= number.end()
    )
    if not spans:
        return None
    start, _, end, form = spans[0]
    gap = quote[number.end() : start]
    if _GAP_LINK.search(gap) or len(gap.split()) > 2:
        return None
    # Due nomi di fila ("mice brains"): conta la testa, l'ultimo.
    while True:
        following = [x for x in spans if x[0] > start and not quote[end : x[0]].strip()]
        if not following:
            return form
        start, _, end, form = following[0]


def _count_unit_cues(record: dict[str, Any], forms: dict[str, str]) -> list[str]:
    """Conteggi la cui unita non e il tipo della forma contata nel task delle unita."""

    cues: list[str] = []
    for count in record.get("counts") or []:
        unit, quote = str(count.get("unit") or ""), str(count.get("quote", ""))
        if not unit or _REPLICATE_WORDS.search(quote):
            continue
        form = _counted_form(quote, forms)
        if form is None:
            continue
        kind = forms[form]
        if kind == unit or (kind == "CellLine" and unit in {"Cell", "CellCulture"}):
            continue
        cues.append(
            f"counts vs units: the count {quote!r} has unit {unit!r}, but the units task "
            f"types {form!r} as {kind!r}; check which one follows the guidelines"
        )
    return cues


def candidates_for(
    text: str, record: dict[str, Any], rules: tuple[str, ...] = RULES
) -> list[tuple[str, str]]:
    """Coppie (task, indizio) di un passaggio."""

    out: list[tuple[str, str]] = []
    microbial = _MICROBIAL.search(text) is not None
    for count in record.get("counts") or []:
        quote = str(count.get("quote", ""))
        if "lanes" in rules and _INSTRUMENT_PARTS.search(quote):
            out.append(
                (
                    "counts",
                    f"sections 3-4 (v1.5): {quote!r} counts sequencing lanes or flow cells, "
                    "which are parts of the instrument and not counts",
                )
            )
        elif (
            "colonies" in rules
            and _COLONY.search(quote)
            and microbial
            and count.get("unit") == "Object"
        ):
            out.append(
                (
                    "counts",
                    f"section 4 (v1.5): {quote!r} may count colonies of a microbial isolate, "
                    'which get unit ""; Object only for colonies of cultured cells',
                )
            )
    forms = _forms(record)
    if "count-unit" in rules:
        out += [("counts", cue) for cue in _count_unit_cues(record, forms)]
    if "units" in record:
        for form, kind in forms.items():
            if "lanes" in rules and _INSTRUMENT_PARTS.fullmatch(form):
                out.append(
                    (
                        "units",
                        f"section 3 (v1.5): {form!r} is a part of the sequencing instrument, "
                        "not a unit",
                    )
                )
            elif "colonies" in rules and _COLONY.fullmatch(form) and kind == "Object" and microbial:
                out.append(
                    (
                        "units",
                        f"section 3 (v1.5): {form!r} may be colonies of a microbial isolate, "
                        "which are not units; Object only for colonies of cultured cells",
                    )
                )
        if "named-line" in rules:
            out += [("units", cue) for cue in _descriptive_noun_cues(text, forms)]
    if "material-into" in rules and "relations" in record:
        phrases = sorted({m.group(0) for m in _MATERIAL_INTO.finditer(text)})
        for phrase in phrases:
            out.append(
                (
                    "relations",
                    f"section 5 (v1.5): {phrase!r} turns one material into another: "
                    '["derived_from", product, source], like "converted into"',
                )
            )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--silver", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rules", nargs="+", choices=RULES, default=list(RULES))
    args = parser.parse_args()

    rows: list[dict[str, Any]] = []
    for directory in args.silver:
        passages = {r["passage_id"]: r for r in read_jsonl(directory / "passages.jsonl")}
        for record in read_jsonl(directory / "final.jsonl"):
            passage = passages.get(record["passage_id"])
            if passage is None:
                continue
            for task, cue in candidates_for(passage["text"], record, tuple(args.rules)):
                rows.append(
                    {
                        "silver": directory.name,
                        "passage_id": record["passage_id"],
                        "split": passage.get("split"),
                        "task": task,
                        "cue": cue,
                    }
                )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    summary = Counter(f"{r['silver']}/{r['task']}" for r in rows)
    passages_per = Counter(
        f"{s}/{t}" for s, _, t in {(r["silver"], r["passage_id"], r["task"]) for r in rows}
    )
    print(
        json.dumps(
            {"cues": dict(sorted(summary.items())), "passages": dict(sorted(passages_per.items()))},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
