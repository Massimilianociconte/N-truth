#!/usr/bin/env python3
"""Vista chat di SourceData (entita e ruoli) per il confronto con la lane ausiliaria.

Serve un solo scopo: misurare MiniCPM5-2B sullo **stesso** test e con la
**stessa** metrica del classificatore ModernBERT-bio della lane ausiliaria
(micro-F1 seqeval sulle parole), cosi il confronto con il suo risultato e alla
pari. Non e dato N-Truth: e dominio ausiliario, mai validazione.

Governance. La decisione di licenza nel repository blocca training e metriche
su SourceData finche non esiste una chiusura di scope. La lane ausiliaria usa
l'export legato alla chiusura ``LSC-SOURCEDATA-20260825`` (campo
``licence_closure_id`` nel manifest). Questo script esporta tutto solo se il
manifest porta una chiusura e l'operatore la ripete con ``--licence-closure-id``;
altrimenti scrive un piccolo campione marcato ``format_check_only``, utile a
validare il formato in locale e inutilizzabile per il training.

Uso:
  uv run python training/scripts/export_sourcedata_generative.py \\
    --data-dir <export v2.0.3> --out local-data/aux-sourcedata/chat \\
    --licence-closure-id LSC-SOURCEDATA-20260825
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages"))

from ntruth.training.span_tags import tags_to_items  # noqa: E402

SYSTEM_PROMPT = (
    "You annotate biomedical figure legends. List every mention of these entity "
    "types in text order: SMALL_MOLECULE, GENEPROD, SUBCELLULAR, CELL_LINE, CELL_TYPE, "
    "TISSUE, ORGANISM, DISEASE, EXP_ASSAY. For GENEPROD and SMALL_MOLECULE add the "
    "experimental role: C if the entity is controlled or perturbed by the "
    "experimenter, M if it is measured, empty otherwise. Copy each mention exactly "
    "as it appears in the text. Answer with one JSON array of "
    "[mention, type, role] triples and nothing else; answer [] if there is none."
)
SPLITS = {"train": "train", "validation": "valid", "test": "test"}


def words_and_tags(row: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Accetta sia l'export della lane (campi in radice) sia ``task_corpora`` (payload)."""
    source = row.get("payload") if "tokens" not in row else row
    if not isinstance(source, dict):
        raise ValueError(f"riga senza parole: {row.get('record_id')}")
    return list(source["tokens"]), list(source["entity_labels"]), list(source["role_labels"])


def chat_row(row: dict[str, Any]) -> dict[str, Any]:
    words, entity_tags, role_tags = words_and_tags(row)
    items = tags_to_items(words, entity_tags, role_tags)
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": " ".join(words)},
            {
                "role": "assistant",
                "content": json.dumps(items, ensure_ascii=False, separators=(",", ":")),
            },
        ],
        "record_id": row.get("record_id"),
    }


def closure_granted(manifest: dict[str, Any], declared: str | None) -> bool:
    bound = manifest.get("licence_closure_id")
    if declared is None:
        return False
    if bound != declared:
        raise SystemExit(
            f"chiusura dichiarata {declared!r} diversa da quella del manifest {bound!r}: "
            "l'export non e legato a questa chiusura"
        )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--licence-closure-id", default=None)
    parser.add_argument(
        "--format-check", type=int, default=50, help="righe per split senza chiusura"
    )
    args = parser.parse_args()

    manifest_path = args.data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    full = closure_granted(manifest, args.licence_closure_id)
    args.out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    digests: dict[str, str] = {}
    for source_name, target_name in SPLITS.items():
        source = args.data_dir / f"{source_name}.jsonl"
        target = args.out / f"{target_name}.jsonl"
        digest = hashlib.sha256()
        written = 0
        with source.open(encoding="utf-8") as reader, target.open("w", encoding="utf-8") as writer:
            for line in reader:
                if not full and written >= args.format_check:
                    break
                encoded = json.dumps(chat_row(json.loads(line)), ensure_ascii=False) + "\n"
                writer.write(encoded)
                digest.update(encoded.encode("utf-8"))
                written += 1
        counts[target_name] = written
        digests[target_name] = digest.hexdigest()
    report = {
        "schema_version": "ntruth-aux-sourcedata-chat/1.0.0",
        "scope": "LOCAL_AUXILIARY_ENGINEERING_ONLY",
        "format_check_only": not full,
        "licence_closure_id": args.licence_closure_id if full else None,
        "source_manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "rows": counts,
        "rows_sha256": digests,
        "system_prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
        "limits": [
            "mai validazione N-Truth",
            "nessuna redistribuzione di record derivati o pesi",
            "test usato solo per il confronto finale con la lane ausiliaria",
        ],
    }
    (args.out / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
