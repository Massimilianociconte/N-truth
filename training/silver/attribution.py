#!/usr/bin/env python3
"""Tabella di attribuzione per articolo del silver (CC BY richiede attribuzione).

Per ogni articolo con almeno un passaggio nell'annotazione finale: identificativi,
titolo, autori, rivista, anno, licenza verificata e nota delle modifiche. Serve a
ogni uso non locale del silver (lane Colab su Drive privato) e resta accanto ai dati.

Uso:
  uv run python training/silver/attribution.py --root "$NTRUTH_DATA_ARCHIVE" \\
      --version v2026-09-27
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LICENCE_URLS = {
    "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
}


def licence_url(licence: str) -> str:
    if licence in LICENCE_URLS:
        return LICENCE_URLS[licence]
    version = licence.removeprefix("CC BY ").strip()
    return f"https://creativecommons.org/licenses/by/{version}/"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--version", default="v2026-09-27")
    parser.add_argument("--dir", type=Path, default=None, help="cartella dei passaggi annotati")
    args = parser.parse_args()

    raw = args.root / "raw" / "silver_methods" / args.version
    processed = args.dir or args.root / "processed" / "silver_methods" / args.version
    provenance = {row["pmcid"]: row for row in read_jsonl(raw / "provenance.jsonl")}
    passages = {row["passage_id"]: row for row in read_jsonl(processed / "passages.jsonl")}
    final = read_jsonl(processed / "final.jsonl")
    used: Counter[str] = Counter(passages[row["passage_id"]]["pmcid"] for row in final)

    documents = []
    for pmcid in sorted(used):
        meta = provenance[pmcid]
        documents.append(
            {
                "pmcid": pmcid,
                "doi": meta["doi"],
                "title": meta["title"],
                "authors": meta["authors"],
                "journal": meta["journal"],
                "year": meta["pub_year"],
                "licence": meta["licence"],
                "licence_url": licence_url(meta["licence"]),
                "source_url": f"https://europepmc.org/article/PMC/{pmcid}",
                "passages_used": used[pmcid],
            }
        )
    table = {
        "schema_version": "ntruth.silver-methods-attribution.v1",
        "created_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "collection": f"raw/silver_methods/{args.version}",
        "final_sha256": hashlib.sha256((processed / "final.jsonl").read_bytes()).hexdigest(),
        "changes_notice": (
            "Paragraphs excerpted from the Methods section of each article, whitespace "
            "normalised, tables, figures and display formulas removed, numeric superscripts "
            "written as ^; reformatted as chat prompts with JSON annotations (units, counts, "
            "relations, quantities) produced by a teacher model and reconciled. The annotations "
            "are not endorsed by the authors."
        ),
        "documents": documents,
        "summary": {
            "articles": len(documents),
            "passages": sum(used.values()),
            "licences": dict(Counter(d["licence"] for d in documents)),
        },
    }
    out = processed / "attribution.json"
    out.write_text(json.dumps(table, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(table["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
