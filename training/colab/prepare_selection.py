#!/usr/bin/env python3
"""Prepara la cartella della selezione Colab da caricare su Google Drive.

La selezione dei checkpoint e la stessa di ``eval_fast_extract.py`` (file, punteggi,
vincoli, regola), con la generazione PyTorch di ``torch_infer.py`` al posto di
mlx-lm. La cartella contiene solo cio che serve, elencato con SHA-256 in
``selection-manifest.json``:

  <out>/fast_extract_select_colab.ipynb
  <out>/selection/<nome>/
      selection-manifest.json
      code/repo.zip                  pacchetto ntruth e script di valutazione
      data/<build>-dev.zip           file dev-*.jsonl e manifest del build (mai test)
      reference/<run>/adapter/       adapter di riferimento (es. e20-base scelto)
      reference/<run>/mlx-<build>/   sue predizioni MLX sul dev di quel build
      metadata/model-provenance.json, data-use-record.json

Gli zip sono deterministici (date fisse, ordine fisso): stesso input, stessi byte.

Uso:
  uv run python training/colab/prepare_selection.py --name e21 \\
    --build local-data/fast-extract/build-e21 --build local-data/fast-extract/build-e20 \\
    --reference-run e20-base \\
    --reference-adapter local-data/fast-extract/runs/e20-base/selection/selected-adapter \\
    --reference-mlx build-e20=local-data/fast-extract/runs/e20-base/selection/0018248 \\
    --data-use-record <json> --out local-data/fast-extract/drive-upload/dataset-n-truth
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COLAB = ROOT / "training" / "colab"
#: Il codice che la valutazione importa: pacchetto ntruth e i due script.
CODE_FILES = (
    "training/scripts/eval_fast_extract.py",
    "training/colab/torch_infer.py",
    "training/colab/train_lora_torch.py",
)
ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as reader:
        for chunk in iter(lambda: reader.read(1 << 22), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_zip(target: Path, members: list[tuple[str, Path]]) -> None:
    """Zip deterministico: membri ordinati, data fissa, permessi fissi."""

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name, path in sorted(members):
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())


def code_members(root: Path) -> list[tuple[str, Path]]:
    package = root / "packages" / "ntruth"
    members = [
        (path.relative_to(root).as_posix(), path)
        for path in package.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    ]
    members += [(name, root / name) for name in CODE_FILES]
    return members


def dev_members(build: Path) -> list[tuple[str, Path]]:
    """File di sviluppo del build, controllati contro il suo manifest; mai il test."""

    manifest = json.loads((build / "manifest.json").read_text(encoding="utf-8"))
    expected = manifest["files"]["eval"]
    members = [("manifest.json", build / "manifest.json")]
    for path in sorted((build / "eval").glob("dev-*.jsonl")):
        if sha256(path) != expected[path.name]["sha256"]:
            raise SystemExit(f"{path}: diverso dal manifest del build")
        members.append((f"eval/{path.name}", path))
    if len(members) == 1:
        raise SystemExit(f"{build}: nessun file di sviluppo")
    return members


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--name", required=True, help="nome della cartella in selection/")
    parser.add_argument("--build", type=Path, action="append", required=True)
    parser.add_argument("--reference-run", default=None)
    parser.add_argument("--reference-adapter", type=Path, default=None)
    parser.add_argument(
        "--reference-mlx",
        action="append",
        default=[],
        metavar="BUILD=DIR",
        help="predizioni MLX del riferimento sul dev di un build (pred-*.jsonl, report.json)",
    )
    parser.add_argument("--model", type=Path, default=ROOT / "models/local/minicpm5-2b-bf16")
    parser.add_argument("--data-use-record", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    target = args.out / "selection" / args.name
    if target.exists():
        shutil.rmtree(target)
    for sub in ("code", "data", "metadata"):
        (target / sub).mkdir(parents=True)

    write_zip(target / "code" / "repo.zip", code_members(ROOT))
    builds = {}
    for build in args.build:
        manifest = json.loads((build / "manifest.json").read_text(encoding="utf-8"))
        write_zip(target / "data" / f"{build.name}-dev.zip", dev_members(build))
        builds[build.name] = {
            "train_sha256": manifest["files"]["train.jsonl"]["sha256"],
            "dev_files": sorted(n for n in manifest["files"]["eval"] if n.startswith("dev-")),
        }
    reference = None
    if args.reference_run:
        if args.reference_adapter is None:
            raise SystemExit("--reference-run richiede --reference-adapter")
        ref = target / "reference" / args.reference_run
        (ref / "adapter").mkdir(parents=True)
        for name in ("adapter_config.json", "adapters.safetensors"):
            shutil.copyfile(args.reference_adapter / name, ref / "adapter" / name)
        mlx = {}
        for item in args.reference_mlx:
            build_name, _, folder = item.partition("=")
            source = Path(folder)
            out = ref / f"mlx-{build_name}"
            out.mkdir()
            for path in sorted(source.glob("pred-dev-*.jsonl")):
                shutil.copyfile(path, out / path.name)
            shutil.copyfile(source / "report.json", out / "report.json")
            mlx[build_name] = f"reference/{args.reference_run}/mlx-{build_name}"
        reference = {"run": args.reference_run, "mlx_predictions": mlx}
    shutil.copyfile(
        args.model / "model-provenance.json", target / "metadata" / "model-provenance.json"
    )
    shutil.copyfile(args.data_use_record, target / "metadata" / "data-use-record.json")
    notebook = args.out / "fast_extract_select_colab.ipynb"
    shutil.copyfile(COLAB / "fast_extract_select_colab.ipynb", notebook)

    files = {
        p.relative_to(target).as_posix(): {"sha256": sha256(p), "bytes": p.stat().st_size}
        for p in sorted(target.rglob("*"))
        if p.is_file()
    }
    manifest = {
        "schema_version": "ntruth.colab-selection.v1",
        "name": args.name,
        "created_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": (
            "selezione dei checkpoint dell'estrattore rapido su GPU Colab: "
            "eval_fast_extract.py --backend torch, stessa regola del Mac"
        ),
        "builds": builds,
        "reference": reference,
        "excluded": ["file di test di ogni fonte (il test si esegue una volta, sul Mac)"],
        "files": files,
        "notebook_sha256": sha256(notebook),
    }
    (target / "selection-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({"selection": str(target), "files": len(files) + 1}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
