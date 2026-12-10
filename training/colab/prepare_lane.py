#!/usr/bin/env python3
"""Prepara la cartella della lane Colab da caricare su Google Drive.

Copia solo cio che serve al training e lo elenca con SHA-256 in
``lane-manifest.json``. Nessun test, nessun caso locale, nessun peso del modello
(Colab lo scarica dal Hub alla revisione fissata e lo verifica).

Struttura (una cartella immutabile per versione del build):

  <out>/fast_extract_colab.ipynb
  <out>/lanes/fast-extract-<sha8 del train>/      (con --variant: <variante>-<sha8>/)
      lane-manifest.json
      data/train.jsonl.gz, valid.jsonl.gz, build-manifest.json
      code/train_lora_torch.py
      configs/<config>.yaml
      metadata/model-provenance.json, tokenization-fingerprint.json,
               measeval-attribution.json, data-use-record.json,
               silver-attribution-<versione>.json (una per silver del build)

I file gzip sono deterministici (mtime 0, nessun nome): stesso build, stessi byte.

Uso:
  uv run python training/colab/prepare_lane.py --build local-data/fast-extract/build \\
    --fingerprint local-data/fast-extract/drive-lane/tokenization-fingerprint.json \\
    --data-use-record <json> --out local-data/fast-extract/drive-lane/upload

Varianti di uno sweep (E21): una lane per variante, con la config dello sweep e
l'attribuzione di ogni silver del build:
  uv run python training/colab/prepare_lane.py --variant e21-base \\
    --build local-data/fast-extract/build-e21 \\
    --config local-data/fast-extract/sweep-e21/e21-base.yaml \\
    --fingerprint local-data/fast-extract/build-e21/tokenization-fingerprint.json \\
    --silver-attribution local-data/silver-methods/v2026-09-27/attribution.json \\
    --silver-attribution local-data/silver-methods/v2026-09-30/attribution.json \\
    --silver-attribution local-data/silver-methods/v2026-10-01/attribution.json \\
    --data-use-record <json> --out local-data/fast-extract/drive-lane-e21/upload
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
COLAB = ROOT / "training" / "colab"
MEASEVAL_ATTRIBUTION = "manifests/licenses/measeval_attribution_20260927.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def gzip_deterministic(source: Path, target: Path) -> None:
    with (
        source.open("rb") as reader,
        target.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz,
    ):
        shutil.copyfileobj(reader, gz)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument(
        "--config", type=Path, default=ROOT / "training/configs/mlx/fast-extract-lora-bf16.yaml"
    )
    parser.add_argument("--model", type=Path, default=ROOT / "models/local/minicpm5-2b-bf16")
    parser.add_argument("--fingerprint", type=Path, required=True)
    parser.add_argument("--data-use-record", type=Path, required=True)
    parser.add_argument("--archive", type=Path, default=os.environ.get("NTRUTH_DATA_ARCHIVE"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--silver-attribution",
        type=Path,
        action="append",
        default=[],
        help="attribution.json di un silver (ripetibile: una per silver del build)",
    )
    parser.add_argument(
        "--variant",
        default=None,
        help="nome della variante dello sweep: entra nel nome della lane",
    )
    args = parser.parse_args()
    if args.archive is None:
        raise SystemExit("indicare --archive o NTRUTH_DATA_ARCHIVE")

    build = json.loads((args.build / "manifest.json").read_text(encoding="utf-8"))
    silver_sources = sorted(s for s in build.get("train_by_source", {}) if s.startswith("silver"))
    has_silver = bool(silver_sources)
    if len(args.silver_attribution) < len(silver_sources):
        raise SystemExit(
            f"il build contiene {silver_sources}: serve un --silver-attribution per silver (CC BY)"
        )
    # La cartella del silver e la sua versione (v2026-09-27/attribution.json).
    attributions = {path.parent.name: path for path in args.silver_attribution}
    for name in ("train.jsonl", "valid.jsonl"):
        if sha256(args.build / name) != build["files"][name]["sha256"]:
            raise SystemExit(f"{name} diverso dal manifest del build")
    # La replica PyTorch salva e riprende solo a fine accumulo: meglio fermarsi qui
    # che a training avviato su Colab.
    config = yaml.safe_load(args.config.read_text(encoding="utf-8")) or {}
    accum = int(config.get("grad_accumulation_steps", 1))
    if "save_every" in config and int(config["save_every"]) % accum:
        raise SystemExit(
            f"{args.config.name}: save_every {config['save_every']} non e multiplo di "
            f"grad_accumulation_steps {accum}"
        )
    fingerprint = json.loads(args.fingerprint.read_text(encoding="utf-8"))
    if fingerprint["examples"]["train"] != build["files"]["train.jsonl"]["examples"]:
        raise SystemExit("impronta calcolata su un altro build")

    sha8 = build["files"]["train.jsonl"]["sha256"][:8]
    lane_id = f"{args.variant}-{sha8}" if args.variant else f"fast-extract-{sha8}"
    lane = args.out / "lanes" / lane_id
    if lane.exists():
        shutil.rmtree(lane)
    for sub in ("data", "code", "configs", "metadata"):
        (lane / sub).mkdir(parents=True)

    for name in ("train.jsonl", "valid.jsonl"):
        gzip_deterministic(args.build / name, lane / "data" / f"{name}.gz")
    shutil.copyfile(args.build / "manifest.json", lane / "data" / "build-manifest.json")
    shutil.copyfile(COLAB / "train_lora_torch.py", lane / "code" / "train_lora_torch.py")
    shutil.copyfile(args.config, lane / "configs" / args.config.name)
    shutil.copyfile(
        args.model / "model-provenance.json", lane / "metadata" / "model-provenance.json"
    )
    shutil.copyfile(args.fingerprint, lane / "metadata" / "tokenization-fingerprint.json")
    shutil.copyfile(
        args.archive / MEASEVAL_ATTRIBUTION, lane / "metadata" / "measeval-attribution.json"
    )
    shutil.copyfile(args.data_use_record, lane / "metadata" / "data-use-record.json")
    for version, path in sorted(attributions.items()):
        shutil.copyfile(path, lane / "metadata" / f"silver-attribution-{version}.json")
    notebook = args.out / "fast_extract_colab.ipynb"
    shutil.copyfile(COLAB / "fast_extract_colab.ipynb", notebook)

    provenance = json.loads((args.model / "model-provenance.json").read_text(encoding="utf-8"))
    files = {
        str(p.relative_to(lane)): {"sha256": sha256(p), "bytes": p.stat().st_size}
        for p in sorted(lane.rglob("*"))
        if p.is_file()
    }
    manifest = {
        "schema_version": "ntruth.colab-lane.v1",
        "lane_id": lane_id,
        "created_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            f"estrattore rapido (Train A pre-grafo), variante {args.variant or 'E18'}: "
            "LoRA MiniCPM5-2B su GPU Colab"
        ),
        "variant": args.variant,
        "build": {
            "schema_version": build["schema_version"],
            "train_sha256": build["files"]["train.jsonl"]["sha256"],
            "valid_sha256": build["files"]["valid.jsonl"]["sha256"],
            "train_examples": build["files"]["train.jsonl"]["examples"],
            "valid_examples": build["files"]["valid.jsonl"]["examples"],
            "tokens": build["tokens"],
            "train_by_source": build["train_by_source"],
        },
        "config": f"configs/{args.config.name}",
        "model": {
            "repository": provenance["repository"],
            "revision": provenance["revision"],
            "weight_sha256": provenance["weight_sha256"],
            "licence": provenance.get("license"),
        },
        "backend": "code/train_lora_torch.py (replica di mlx-lm 0.31.3, adapter in formato mlx-lm)",
        "note": "valid.jsonl (solo loss di validazione) e quello del build, come nel run locale",
        "silver": (
            "passaggi Metodi CC BY/CC0 annotati da un modello insegnante (silver, non gold); "
            "attribuzione per articolo in metadata/silver-attribution-<versione>.json"
            if has_silver
            else None
        ),
        "excluded": [
            "split di test (uso unico, sul Mac)",
            "file di sviluppo della selezione, sonde, casi locali (restano sul Mac)",
            "pesi del modello (scaricati dal Hub e verificati)",
        ],
        "files": files,
        "notebook_sha256": sha256(notebook),
    }
    (lane / "lane-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({"lane": str(lane), "files": len(files) + 1}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
