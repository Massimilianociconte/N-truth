#!/usr/bin/env python3
"""Audit del livello canonico: inventario, qualita, contaminazione, licenze, copertura.

Legge ``local-data/pipeline/canonical/*.jsonl`` (prodotto da
``build_canonical.py``) e scrive in ``local-data/pipeline/reports/``:

    audit_summary.json        tutte le metriche calcolate, per fonte e globali
    inventory.csv             una riga per fonte (DATASET_INVENTORY)
    coverage_matrix.csv       task x difficolta x fonte x origine x lingua x famiglia d'errore
    contamination.json        13-grammi condivisi con testi di valutazione e tra fonti

I report restano locali: descrivono dati di terzi e testi non ridistribuibili.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.schemas.core import content_checksum  # noqa: E402
from ntruth.training.data_audit import (  # noqa: E402
    AuditRow,
    cross_split_group_leakage,
    estimated_tokens,
    exact_duplicates,
    guess_language,
    inconsistent_labels,
    length_profile,
    minhash_signatures,
    near_duplicate_pairs,
    ngram_contamination,
    template_signature,
    text_hash,
)

TOKEN_BUCKETS = (512, 1024, 2048, 4096, 8192, 16384)


def load(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def references() -> dict[str, str]:
    """Testi di valutazione e sviluppo che non devono comparire nel training."""

    refs: dict[str, str] = {}
    for line in (ROOT / "benchmarks/fewshot_p0/cases.jsonl").read_text().splitlines():
        case = json.loads(line)
        refs[f"b4:{case['case_id']}"] = case.get("source_text") or ""
    for path in sorted((ROOT / "tests/scientific_fixtures").glob("uc*/methods.md")):
        refs[f"fixture:{path.parent.name}"] = path.read_text()
    for path in sorted((ROOT / "data/annotations/reality-check").rglob("sources/*")):
        if path.is_file() and path.suffix in {".md", ".txt"}:
            refs[f"reality-check:{path.parent.parent.name}"] = path.read_text()
    for path in sorted((ROOT / "local-data/validation").rglob("*.ir.txt")):
        refs[f"local-validation:{path.stem}"] = path.read_text()
    return refs


def bucket(tokens: int) -> str:
    for limit in TOKEN_BUCKETS:
        if tokens <= limit:
            return f"<={limit}"
    return f">{TOKEN_BUCKETS[-1]}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pipeline", type=Path, default=ROOT / "local-data" / "pipeline")
    args = parser.parse_args()
    canonical_dir = args.pipeline / "canonical"
    reports = args.pipeline / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    sources = sorted(
        path for path in canonical_dir.glob("*.jsonl") if path.name != "rejected.jsonl"
    )
    summary: dict[str, Any] = {"sources": {}}
    all_rows: list[AuditRow] = []
    coverage: Counter[tuple[str, ...]] = Counter()
    inventory: list[dict[str, Any]] = []
    for path in sources:
        records = load(path)
        name = path.stem
        rows = [
            AuditRow(
                sample_id=record["sample_id"],
                source=name,
                split=record.get("source_split") or "",
                text=record["input_text"],
                target_hash=content_checksum(record.get("target")),
                groups={key: value for key, value in (record.get("groups") or {}).items() if value},
            )
            for record in records
        ]
        all_rows.extend(rows)
        chars = [len(row.text) for row in rows]
        tokens = [estimated_tokens(row.text) for row in rows]
        languages = Counter(guess_language(row.text) for row in rows)
        splits = Counter(row.split for row in rows)
        exact = exact_duplicates(rows)
        split_of = {row.sample_id: row.split for row in rows}
        exact_cross_split = sum(
            1 for ids in exact.values() if len({split_of[item] for item in ids}) > 1
        )
        signatures = minhash_signatures([row.text for row in rows])
        pairs, oversized = near_duplicate_pairs(signatures)
        cross_split_near = sum(
            1 for left, right, _ in pairs if rows[left].split != rows[right].split
        )
        templates = Counter(template_signature(row.text) for row in rows)
        template_splits: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            template_splits[template_signature(row.text)].add(row.split)
        leakage = cross_split_group_leakage(rows)
        inconsistent = inconsistent_labels(rows)
        tasks = Counter(record["task"] for record in records)
        origins = Counter(record["origin"] for record in records)
        eligible = sum(bool(record["eligibility"]["training_eligible"]) for record in records)
        eval_eligible = sum(
            bool(record["eligibility"]["evaluation_eligible"]) for record in records
        )
        license_ids = Counter(record["license"]["license_id"] for record in records)
        training_allowed = Counter(str(record["license"]["training_allowed"]) for record in records)
        for record in records:
            for task, family in (
                (task, family)
                for task in record.get("tasks") or [record["task"]]
                for family in record.get("error_families") or ["none"]
            ):
                coverage[
                    (
                        task,
                        record.get("difficulty", "unrated"),
                        name,
                        record["origin"],
                        guess_language(record["input_text"]),
                        family,
                        str(bool(record["eligibility"]["training_eligible"])),
                    )
                ] += 1
        summary["sources"][name] = {
            "records": len(rows),
            "splits": dict(splits),
            "chars": length_profile(chars),
            "estimated_tokens": length_profile(tokens),
            "token_buckets": dict(Counter(bucket(item) for item in tokens)),
            "languages": dict(languages),
            "tasks": dict(tasks),
            "origins": dict(origins),
            "training_eligible": eligible,
            "evaluation_eligible": eval_eligible,
            "license_ids": dict(license_ids),
            "license_training_allowed": dict(training_allowed),
            "exact_duplicate_groups": len(exact),
            "records_in_exact_duplicate_groups": sum(len(ids) for ids in exact.values()),
            "exact_duplicate_groups_across_splits": exact_cross_split,
            "near_duplicate_pairs_j080": len(pairs),
            "near_duplicate_pairs_across_splits": cross_split_near,
            "oversized_lsh_buckets": oversized,
            "unique_templates": len(templates),
            "template_ratio": round(len(templates) / max(1, len(rows)), 4),
            "top_template_share": round(templates.most_common(1)[0][1] / max(1, len(rows)), 4),
            "templates_in_multiple_splits": sum(
                1 for found in template_splits.values() if len(found) > 1
            ),
            "group_leakage": leakage,
            "texts_with_inconsistent_targets": len(inconsistent),
        }
        inventory.append(
            {
                "name": name,
                "records": len(rows),
                "splits": json.dumps(dict(splits)),
                "origin": json.dumps(dict(origins)),
                "language": json.dumps(dict(languages)),
                "tasks": json.dumps(dict(tasks)),
                "chars_p50": summary["sources"][name]["chars"].get("p50"),
                "chars_p99": summary["sources"][name]["chars"].get("p99"),
                "est_tokens_p50": summary["sources"][name]["estimated_tokens"].get("p50"),
                "est_tokens_max": summary["sources"][name]["estimated_tokens"].get("max"),
                "license": json.dumps(dict(license_ids)),
                "training_allowed": json.dumps(dict(training_allowed)),
                "training_eligible_records": eligible,
                "evaluation_eligible_records": eval_eligible,
                "exact_dup_groups": len(exact),
                "near_dup_pairs": len(pairs),
                "unique_templates": len(templates),
                "inconsistent_label_texts": len(inconsistent),
                "families_leaking_across_splits": json.dumps(
                    {key: value["families_in_multiple_splits"] for key, value in leakage.items()}
                ),
            }
        )
        print(
            f"{name}: {len(rows)} record, {len(pairs)} coppie quasi-duplicate, {len(templates)} template",
            flush=True,
        )

    # Contaminazione: testi di valutazione e sovrapposizioni tra fonti.
    refs = references()
    contamination = {
        sample: [ref for ref in matched if ref != sample]
        for sample, matched in ngram_contamination(all_rows, refs).items()
    }
    contamination = {sample: matched for sample, matched in contamination.items() if matched}
    # I testi sintetici sono troppo corti per i 13-grammi: si confrontano anche
    # gli scheletri di frase con quelli dei casi di sviluppo e delle fixture.
    reference_templates = {template_signature(text): key for key, text in refs.items()}
    template_hits = {
        row.sample_id: reference_templates[template_signature(row.text)]
        for row in all_rows
        if row.source != "b4-constrained-dev"
        and template_signature(row.text) in reference_templates
    }
    by_source: dict[str, int] = Counter(sample.split(":", 1)[0] for sample in contamination)
    cross_source: dict[str, int] = Counter()
    hashes: dict[str, set[str]] = defaultdict(set)
    for row in all_rows:
        hashes[text_hash(row.text)].add(row.source)
    for found in hashes.values():
        if len(found) > 1:
            cross_source["+".join(sorted(found))] += 1
    (reports / "contamination.json").write_text(
        json.dumps(
            {
                "reference_texts": len(refs),
                "reference_groups": dict(Counter(key.split(":", 1)[0] for key in refs)),
                "records_sharing_13gram_with_references": len(contamination),
                "by_record_prefix": dict(by_source),
                "examples": dict(list(contamination.items())[:30]),
                "records_sharing_template_with_references": len(template_hits),
                "template_examples": dict(list(template_hits.items())[:30]),
                "identical_texts_shared_between_sources": dict(cross_source),
            },
            indent=1,
        )
        + "\n"
    )
    summary["contamination"] = {
        "records_sharing_13gram_with_references": len(contamination),
        "by_record_prefix": dict(by_source),
        "records_sharing_template_with_references": len(template_hits),
        "identical_texts_shared_between_sources": dict(cross_source),
    }
    (reports / "audit_summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    with (reports / "inventory.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(inventory[0]))
        writer.writeheader()
        writer.writerows(inventory)
    with (reports / "coverage_matrix.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "task",
                "difficulty",
                "source",
                "origin",
                "language",
                "error_family",
                "training_eligible",
                "records",
            ]
        )
        for key, count in sorted(coverage.items()):
            writer.writerow([*key, count])
    print(
        "contaminazione:",
        len(contamination),
        "record condividono 13-grammi con testi di valutazione",
    )
    print("testi identici tra fonti:", dict(cross_source))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
