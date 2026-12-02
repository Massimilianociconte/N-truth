#!/usr/bin/env python3
"""Seleziona i passaggi Metodi da annotare e prepara i lotti per le due passate.

Dagli articoli ammessi da ``harvest_methods.py``:

1. estrae i paragrafi Metodi (40-300 parole, niente tabelle, figure, formule);
2. scarta i passaggi che condividono un 13-gramma con i testi di valutazione
   (dev e test del build, B4, sonde, casi locali) o con un passaggio gia scelto
   (testo boilerplate ripetuto tra articoli);
3. sceglie, a rotazione sugli strati, prima il passaggio piu ricco di conteggi e
   relazioni di ogni articolo, poi un secondo da un'altra sottosezione, poi una
   quota di passaggi senza conteggi (negativi naturali, con quantita);
4. assegna lo split per articolo (80/10/10), mai per passaggio;
   con ``--profile targeted`` (silver mirato) i passaggi ricchi si ordinano prima
   per numero di costrutti rari (gabbie, cucciolate, coorti, pool, lotti, repliche
   tecniche e biologiche, esclusioni, dimensione del campione, allocazione, n
   analizzati) e i negativi sono "difficili": nessun conteggio, ma numeri che
   sembrano conteggi (gruppi, ripetizioni, eta, dosi, rapporti);
5. scrive ``passages.jsonl``, i lotti di annotazione (solo id e testo) e
   ``selection_manifest.json``.

Uso:
  uv run python training/silver/select_passages.py --root "$NTRUTH_DATA_ARCHIVE" \\
      --version v2026-09-27 --eval-build local-data/fast-extract/build
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ntruth.training.silver_methods import (
    Passage,
    methods_passages,
    methods_sections,
    signal_score,
    signals,
)

ROOT = Path(__file__).resolve().parents[2]
NGRAM = 13

#: Costrutti rari nel primo silver e decisivi per N-Truth (profilo ``targeted``).
RARE_CONSTRUCTS: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "cage": r"\bcages?\b",
        "litter": r"\b(?:litters?|dams?|clutch(?:es)?)\b",
        "cohort": r"\bcohorts?\b",
        "pool": r"\b(?:pools?|pooled)\b",
        "batch": r"\bbatch(?:es)?\b",
        "technical": r"\btechnical (?:replicates?|triplicates?|duplicates?)\b",
        "biological": r"\bbiological(?:ly)? (?:replicates?|independent)\b",
        "excluded": r"\b(?:excluded|died|dead|lost|removed from|humane end ?points?|drop(?:ped)? out)\b",
        "planned": r"\b(?:power analysis|sample size|a priori)\b",
        "allocated": r"\b(?:randomly (?:assigned|allocated|divided|distributed)|randomi[sz]ed (?:to|into))\b",
        "analyzed": r"\b(?:analy[sz]ed|included in the (?:final )?analysis|n (?:represents|indicates|refers))\b",
        "plate_unit": r"\b(?:independent|separate|different) plates\b",
        "aliquot": r"\b(?:aliquots?|freeze[- ]thaw)\b",
    }.items()
}
#: Terzo giro (profilo ``targeted2``): i tipi e le fasi ancora scarsi dopo i due silver.
RARE_CONSTRUCTS_2: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "organoid": r"\borganoids?\b",
        "primary_culture": r"\bprimary (?:cultures?|neurons|hepatocytes|cells)\b",
        "cell_passage": r"\bpassages? (?:number|\d)|\bat passage\b",
        "cell_line": r"\bcell lines?\b",
        "run_library": r"\b(?:sequencing runs?|flow cells?|lanes?|librar(?:y|ies))\b",
        "cohort": r"\bcohorts?\b",
        "pool": r"\b(?:pools?|pooled)\b",
        "batch": r"\bbatch(?:es)?\b",
        "object": r"\b(?:nuclei|puncta|spines|colonies|foci)\b",
        "plate": r"\bplates?\b",
        "planned": r"\b(?:power analysis|sample size|a priori)\b",
        "excluded": r"\b(?:excluded|discarded|withdrew|lost to follow-up|drop(?:ped)? out)\b",
        "explant": r"\bexplants?\b",
        "thaw": r"\b(?:thaw(?:ed|s)?|freeze[- ]thaw)\b",
    }.items()
}
#: Numeri che sembrano conteggi ma non lo sono (negativi difficili).
CONFUSERS = re.compile(
    r"\b(?:\d+|two|three|four|five|six) (?:groups|times|doses|time ?points|conditions|cycles)\b|"
    r"\b\d+[- ](?:week|day|month)s?[- ]old\b|\b\d+\s?:\s?\d+\b|\bmg/kg\b",
    re.IGNORECASE,
)


def rare_constructs(text: str, profile: str = "targeted") -> list[str]:
    patterns = RARE_CONSTRUCTS_2 if profile == "targeted2" else RARE_CONSTRUCTS
    return [name for name, pattern in patterns.items() if pattern.search(text)]


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def ngrams(text: str) -> set[tuple[str, ...]]:
    words = tokens(text)
    return {tuple(words[i : i + NGRAM]) for i in range(len(words) - NGRAM + 1)}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def reference_texts(eval_build: Path) -> dict[str, str]:
    """Testi che il silver non deve contenere: valutazione del build e set N-Truth."""

    refs: dict[str, str] = {}
    for path in sorted((eval_build / "eval").glob("*.jsonl")):
        if path.name.startswith("._"):
            continue
        for row in read_jsonl(path):
            if row.get("text"):
                refs[f"{path.stem}:{row['example_id']}"] = row["text"]
    cases = ROOT / "benchmarks" / "fewshot_p0" / "cases.jsonl"
    if cases.is_file():
        for case in read_jsonl(cases):
            refs[f"b4:{case['case_id']}"] = str(case.get("source_text", ""))
    probes = ROOT / "local-data" / "pipeline" / "evaluation" / "contrast_probes.jsonl"
    if probes.is_file():
        for probe in read_jsonl(probes):
            refs[f"probe:{probe['probe_id']}"] = probe["text"]
    # Casi di validazione locale (mai nel repository): qualunque raccolta sotto local-data/validation.
    for path in sorted((ROOT / "local-data" / "validation").glob("*/ir_text/*.txt")):
        refs[f"local-validation:{path.stem}"] = path.read_text(encoding="utf-8")
    return refs


def rank(seed: str, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def split_of(seed: str, group: str) -> str:
    bucket = int(rank(f"{seed}:split", group)[:8], 16) % 100
    return "train" if bucket < 80 else "validation" if bucket < 90 else "test"


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, required=True, help="radice N-Truth-Datasets")
    parser.add_argument("--version", default="v2026-09-27")
    parser.add_argument("--eval-build", type=Path, default=ROOT / "local-data/fast-extract/build")
    parser.add_argument("--rich", type=int, default=950, help="passaggi con conteggi")
    parser.add_argument("--low", type=int, default=300, help="passaggi senza conteggi")
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--seed", default="20260927")
    parser.add_argument("--profile", choices=("base", "targeted", "targeted2"), default="base")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    raw = args.root / "raw" / "silver_methods" / args.version
    out = args.out or args.root / "processed" / "silver_methods" / args.version
    provenance = {row["pmcid"]: row for row in read_jsonl(raw / "provenance.jsonl")}

    reference_index: set[tuple[str, ...]] = set()
    for text in reference_texts(args.eval_build).values():
        reference_index |= ngrams(text)

    stats: Counter[str] = Counter()
    candidates: dict[str, list[tuple[Passage, dict[str, int]]]] = {}
    for pmcid, row in sorted(provenance.items()):
        root = ET.fromstring((args.root / row["stored_path"]).read_bytes())
        passages = methods_passages(pmcid, methods_sections(root))
        stats["passages_extracted"] += len(passages)
        kept = []
        for passage in passages:
            if ngrams(passage.text) & reference_index:
                stats["dropped_contaminated"] += 1
                continue
            kept.append((passage, signals(passage.text)))
        candidates[pmcid] = kept

    by_stratum: dict[str, list[str]] = defaultdict(list)
    for pmcid in sorted(candidates, key=lambda p: rank(args.seed, p)):
        by_stratum[provenance[pmcid]["stratum"]].append(pmcid)

    chosen: list[tuple[Passage, dict[str, int], str]] = []
    chosen_ids: set[str] = set()
    used_sections: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    selected_grams: Counter[tuple[str, ...]] = Counter()

    def take(passage: Passage, sig: dict[str, int], kind: str) -> bool:
        grams = ngrams(passage.text)
        if passage.passage_id in chosen_ids or sum(selected_grams[g] > 0 for g in grams) >= 3:
            stats["skipped_near_duplicate"] += passage.passage_id not in chosen_ids
            return False
        chosen.append((passage, sig, kind))
        chosen_ids.add(passage.passage_id)
        used_sections[passage.pmcid].add(passage.section_path)
        selected_grams.update(grams)
        return True

    targeted = args.profile in ("targeted", "targeted2")

    def rich_of(pmcid: str) -> list[tuple[Passage, dict[str, int]]]:
        pool = [(p, s) for p, s in candidates[pmcid] if s["counts"] >= 1 and signal_score(s) >= 4]
        if targeted:
            return sorted(
                pool,
                key=lambda ps: (
                    -len(rare_constructs(ps[0].text, args.profile)),
                    -signal_score(ps[1]),
                    ps[0].passage_id,
                ),
            )
        return sorted(pool, key=lambda ps: (-signal_score(ps[1]), ps[0].passage_id))

    # Round 1 e 2: a rotazione sugli strati, un passaggio ricco per articolo per giro.
    for round_index in (0, 1):
        queues = {s: list(ids) for s, ids in sorted(by_stratum.items())}
        while queues and sum(1 for c in chosen if c[2] == "rich") < args.rich:
            for stratum in list(queues):
                if not queues[stratum]:
                    del queues[stratum]
                    continue
                pmcid = queues[stratum].pop(0)
                for passage, sig in rich_of(pmcid):
                    if round_index and passage.section_path in used_sections[pmcid]:
                        continue
                    if take(passage, sig, "rich"):
                        break
                if sum(1 for c in chosen if c[2] == "rich") >= args.rich:
                    break

    # Negativi naturali: passaggi senza conteggi ma con quantita, un articolo alla volta.
    low_taken = 0
    for pmcid in sorted(candidates, key=lambda p: rank(f"{args.seed}:low", p)):
        if low_taken >= args.low:
            break
        pool = [(p, s) for p, s in candidates[pmcid] if s["counts"] == 0 and s["quantities"] >= 1]
        pool.sort(key=lambda ps: rank(args.seed, ps[0].passage_id))
        if targeted:
            # Negativi difficili: prima i passaggi con numeri che sembrano conteggi.
            pool.sort(key=lambda ps: -len(CONFUSERS.findall(ps[0].text)))
        for passage, sig in pool:
            if take(passage, sig, "low"):
                low_taken += 1
                break

    rows = []
    for passage, sig, kind in chosen:
        meta = provenance[passage.pmcid]
        rows.append(
            {
                "passage_id": passage.passage_id,
                "pmcid": passage.pmcid,
                "doi": meta["doi"],
                "licence": meta["licence"],
                "journal": meta["journal"],
                "pub_year": meta["pub_year"],
                "stratum": meta["stratum"],
                "leakage_group": meta["leakage_group"],
                "split": split_of(args.seed, meta["leakage_group"]),
                "section_path": list(passage.section_path),
                "selection": kind,
                "signals": sig,
                "words": passage.words,
                "text": passage.text,
                "text_sha256": hashlib.sha256(passage.text.encode("utf-8")).hexdigest(),
            }
        )
    if targeted:
        for row in rows:
            row["rare_constructs"] = rare_constructs(row["text"], args.profile)
    rows.sort(key=lambda r: rank(f"{args.seed}:order", r["passage_id"]))
    write_jsonl(out / "passages.jsonl", rows)
    batches = [rows[i : i + args.batch_size] for i in range(0, len(rows), args.batch_size)]
    for index, batch in enumerate(batches, start=1):
        write_jsonl(
            out / "batches" / f"batch-{index:03d}.jsonl",
            ({"passage_id": r["passage_id"], "text": r["text"]} for r in batch),
        )

    manifest = {
        "schema_version": "ntruth.silver-methods-selection.v1",
        "created_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tool": "training/silver/select_passages.py",
        "collection": f"raw/silver_methods/{args.version}",
        "seed": args.seed,
        "articles": len(provenance),
        "passages": len(rows),
        "batches": len(batches),
        "batch_size": args.batch_size,
        "stats": dict(stats),
        "by_selection": dict(Counter(r["selection"] for r in rows)),
        "by_split": dict(Counter(r["split"] for r in rows)),
        "by_stratum": dict(sorted(Counter(r["stratum"] for r in rows).items())),
        "profile": args.profile,
        "rare_constructs": dict(
            sorted(Counter(c for r in rows for c in r.get("rare_constructs", [])).items())
        ),
        "articles_used": len({r["pmcid"] for r in rows}),
        "words_p50_max": [
            sorted(r["words"] for r in rows)[len(rows) // 2] if rows else 0,
            max((r["words"] for r in rows), default=0),
        ],
        "contamination": f"{NGRAM}-gram overlap with evaluation texts of {args.eval_build.name} "
        "(dev, test), B4, probes and local validation cases; near-duplicate filter between "
        "selected passages (>= 3 shared 13-grams)",
        "split_rule": "per article (leakage_group), sha256 buckets 80/10/10",
        "status": "SELECTED_UNANNOTATED",
    }
    (out / "selection_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: manifest[k] for k in ("passages", "by_selection", "by_split")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
