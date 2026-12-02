"""Banco locale del sezionamento PDF contro i testi curati di PreClinIE.

Per ogni articolo confronta le parole delle sezioni che il parser marca come
Metodi (Metodi, campioni, statistica, esclusioni) con la sezione Metodi estratta
a mano dagli annotatori di PreClinIE, e quelle marcate come sommario con il
sommario curato. Conta anche gli articoli con la sottosezione statistica
(quando i Metodi curati ne hanno il titolo) e le legende di figura e tabella.
Stampa precisione, richiamo, F1 e tempi; con ``--out`` scrive una riga JSON per
articolo, senza testo.

Gli articoli sono divisi per hash dell'identificativo in ``dev`` e ``held``:
si corregge guardando solo ``dev`` e si misura ``held`` una volta.

Uso:
    uv run python scripts/bench_pdf_sections.py \\
        --root <N-Truth-Datasets>/raw/preclinie/<revisione>/data/pdf_texts --split held

Metodo e risultati: docs/pdf-layout.md.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages"))

_TOKEN = re.compile(r"[a-z]{3,}")


def _tokens(text: str) -> collections.Counter[str]:
    cleaned = text.lower().replace("-\n", "").replace("ﬁ", "fi").replace("ﬂ", "fl")
    return collections.Counter(_TOKEN.findall(cleaned))


def split_of(doc_id: str) -> str:
    return "dev" if int(hashlib.sha256(doc_id.encode()).hexdigest(), 16) % 10 < 5 else "held"


#: Titolo della sottosezione statistica nei Metodi curati.
_STATISTICS_TITLE = re.compile(
    r"(?im)^\W*[\d.]*\s*(statistic(s|al)\s+(analys|method|procedure)|data\s+analys)"
)


def _curated(root: Path) -> dict[str, dict[str, str]]:
    """Metodi e sommario curati per articolo (il sommario segue il titolo e "%^&")."""

    csv.field_size_limit(10**9)
    texts: dict[str, dict[str, str]] = collections.defaultdict(dict)
    with (root / "publications_texts.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["category"] == "method":
                texts[row["doc_id"]]["methods"] = row["text"]
            elif row["category"] == "title^abstract":
                texts[row["doc_id"]]["abstract"] = row["text"].split("%^&", 1)[-1]
    return texts


def _scores(curated: str, ours: str) -> tuple[float, float, float]:
    gold, found = _tokens(curated), _tokens(ours)
    overlap = sum((gold & found).values())
    recall = overlap / max(1, sum(gold.values()))
    precision = overlap / max(1, sum(found.values()))
    f1 = 2 * recall * precision / (recall + precision) if recall + precision else 0.0
    return precision, recall, f1


def _measure(item: tuple[Path, str, dict[str, str]]) -> dict[str, object]:
    from ntruth.parsers.pdf import PdfParser
    from ntruth.parsers.registry import _assemble_text
    from ntruth.schemas.document import SectionRole

    path, doc_id, curated = item
    design = {
        SectionRole.METHODS,
        SectionRole.SAMPLE_DESCRIPTION,
        SectionRole.STATISTICS,
        SectionRole.EXCLUSION,
    }
    started = time.perf_counter()
    try:
        raw = PdfParser().parse(path)
    except Exception as exc:
        return {"doc": doc_id, "error": type(exc).__name__}
    sections, _, text = _assemble_text("bench", raw, [])
    elapsed = time.perf_counter() - started

    def joined(roles: set[SectionRole]) -> str:
        return " ".join(text[s.start : s.end] for s in sections if s.role in roles)

    precision, recall, f1 = _scores(curated.get("methods", ""), joined(design))
    _, _, abstract_f1 = _scores(curated.get("abstract", ""), joined({SectionRole.ABSTRACT}))
    return {
        "doc": doc_id,
        "sections": len(sections),
        "fallback": any(s.role_origin == "fallback_no_headings" for s in sections),
        "has_methods": any(
            s.role is SectionRole.METHODS and s.role_origin != "fallback_no_headings"
            for s in sections
        ),
        "recall": recall,
        "precision": precision,
        "f1": f1,
        "has_abstract": any(s.role is SectionRole.ABSTRACT for s in sections),
        "abstract_f1": abstract_f1,
        "statistics_title": bool(_STATISTICS_TITLE.search(curated.get("methods", ""))),
        "has_statistics": any(s.role is SectionRole.STATISTICS for s in sections),
        "legends": sum(
            s.role in (SectionRole.FIGURE_LEGEND, SectionRole.TABLE_CAPTION) for s in sections
        ),
        "seconds": elapsed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="cartella data/pdf_texts")
    parser.add_argument("--split", choices=("dev", "held", "all"), default="dev")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    pdfs = args.root / "PDF_fulltexts_preclin_annotation"
    items = [
        (pdfs / f"{doc_id}.pdf", doc_id, texts)
        for doc_id, texts in sorted(_curated(args.root).items())
        if "methods" in texts
        and (pdfs / f"{doc_id}.pdf").exists()
        and args.split in ("all", split_of(doc_id))
    ][: args.limit]
    with ProcessPoolExecutor(args.workers) as pool:
        results = list(pool.map(_measure, items, chunksize=2))
    ok = [r for r in results if "error" not in r]
    errors = [r for r in results if "error" in r]
    if not ok:
        print("nessun articolo misurato", file=sys.stderr)
        return 1
    seconds = sorted(float(r["seconds"]) for r in ok)  # type: ignore[arg-type]

    def mean(key: str) -> float:
        return statistics.mean(float(r[key]) for r in ok)  # type: ignore[arg-type]

    print(f"articoli {len(results)}, errori {len(errors)}")
    print(f"una sola sezione {sum(int(r['sections']) <= 1 for r in ok)}")  # type: ignore[call-overload]
    print(f"ripiego senza titoli {sum(bool(r['fallback']) for r in ok)}")
    print(f"con sezione Metodi {sum(bool(r['has_methods']) for r in ok)}")
    print(f"precisione {mean('precision'):.3f}  richiamo {mean('recall'):.3f}  F1 {mean('f1'):.3f}")
    print(f"F1 >= 0.8: {sum(float(r['f1']) >= 0.8 for r in ok)}/{len(ok)}")  # type: ignore[arg-type]
    print(
        f"sommario: trovato {sum(bool(r['has_abstract']) for r in ok)}/{len(ok)}, "
        f"F1 {mean('abstract_f1'):.3f}"
    )
    titled = [r for r in ok if r["statistics_title"]]
    print(
        f"sottosezione statistica: {sum(bool(r['has_statistics']) for r in titled)}/"
        f"{len(titled)} articoli che la intitolano"
    )
    print(f"legende di figura e tabella: {sum(int(r['legends']) for r in ok)}")  # type: ignore[call-overload]
    print(
        f"secondi per PDF: mediana {statistics.median(seconds):.2f}, "
        f"p95 {seconds[int(0.95 * (len(seconds) - 1))]:.2f}, massimo {seconds[-1]:.2f}"
    )
    if args.out:
        args.out.write_text(
            "".join(json.dumps(r) + "\n" for r in results), encoding="utf-8", newline="\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
