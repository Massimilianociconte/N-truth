#!/usr/bin/env python3
"""Esegue i casi di riferimento locali attraverso la pipeline reale e li valuta.

I casi vivono in ``local-data/validation/<nome>/reference_*.json`` (cartella
esclusa da git: testi protetti da licenza o inediti restano sulla macchina). Ogni
caso indica il PDF sorgente, le citazioni del riferimento e le aspettative.

Per ogni caso lo script:

1. analizza il PDF con il percorso reale del desktop (profilo
   ``extended_experimental``, l'unico che accetta PDF);
2. verifica che ogni citazione del riferimento compaia nel testo estratto dalla
   piattaforma, con lo stesso guardrail imposto al modello AI;
3. valuta le aspettative e scrive ``results_<case_id>.json`` accanto al caso.

Il risultato e una diagnostica di sviluppo: i riferimenti sono bozze da
aggiudicare e gli stessi casi non vanno usati per tarare l'estrattore.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.ingest.project import Project  # noqa: E402
from ntruth.parser_ai.citation_guard import QuoteFailure, locate_quote  # noqa: E402
from ntruth.pipeline import analyze_project_v7_adapter  # noqa: E402
from ntruth.rules.loader import load_ruleset  # noqa: E402
from ntruth.schemas.manifest import ReleaseProfile  # noqa: E402
from ntruth.validation import score_expectations, summarize  # noqa: E402


def _quotes(case: dict[str, Any]) -> list[str]:
    items = list(case.get("study", {}).get("evidence", []))
    for block in case.get("blocks", []):
        items += block.get("evidence", [])
    return [item["quote"] for item in items]


def run_case(path: Path) -> dict[str, Any]:
    case = json.loads(path.read_text(encoding="utf-8"))
    source = ROOT / case["source"]["local_pdf"]
    if not source.is_file():
        return {"case_id": case["case_id"], "skipped": f"PDF locale assente: {source.name}"}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "source"
        folder.mkdir()
        shutil.copy(source, folder / "source.pdf")
        project = Project.create(
            Path(tmp) / "workspace",
            name=case["case_id"],
            language="en",
            release_profile=ReleaseProfile.EXTENDED_EXPERIMENTAL,
        )
        project.add(folder)
        result = analyze_project_v7_adapter(project, ruleset=load_ruleset(), lang="it")
        text = "\n".join(result.block_analyses[0].document.texts.values())
    unanchored = [
        quote for quote in _quotes(case) if isinstance(locate_quote(text, quote), QuoteFailure)
    ]
    scored = score_expectations(result, case.get("software_expectations", []))
    return {
        "case_id": case["case_id"],
        "annotation_status": case.get("provenance", {}).get("status"),
        "summary": summarize(scored),
        "reference_quotes_not_in_platform_text": unanchored,
        "expectations": [asdict(item) for item in scored],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT / "local-data" / "validation")
    args = parser.parse_args()
    cases = sorted(args.root.glob("*/reference_*.json"))
    if not cases:
        print(f"nessun caso in {args.root}")
        return 0
    for path in cases:
        outcome = run_case(path)
        target = path.with_name(f"results_{outcome['case_id']}.json")
        target.write_text(json.dumps(outcome, indent=1, ensure_ascii=False, default=str) + "\n")
        if "skipped" in outcome:
            print(f"{outcome['case_id']}: saltato ({outcome['skipped']})")
            continue
        summary = outcome["summary"]
        print(
            f"{outcome['case_id']}: punteggio {summary['score_all']} "
            f"(solo testo {summary['score_text_only']}); superate {summary['passed']}, "
            f"parziali {summary['partial']}, mancate {summary['missed']}"
        )
        for item in outcome["expectations"]:
            print(
                f"  {item['expectation_id']:4s} {item['check']:28s} {item['score']:.1f}  {item['note']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
