#!/usr/bin/env python3
"""Varianti di training dell'estrattore rapido (E20, E21), confrontate sullo stesso sviluppo.

Tre varianti per esperimento, fissate prima dei risultati (E20 qui sotto; E21 le
ripete sui build ``build-e21*``: silver con linee guida v1.4):

| variante | dati | ricetta |
|---|---|---|
| ``e20-base`` | build E20 (E18 + silver v1.3 + silver mirato) | quella di E18: LoRA r32, scale 2, lr 1e-4 |
| ``e20-taskweights`` | build E20 con conteggi e relazioni silver ripetuti 2 volte | come sopra |
| ``e20-taskweights-lr2e-4`` | come la precedente | lr di picco 2e-4, coseno fino a 2e-5 |

Ogni variante allena 2 epoche sul proprio ``train.jsonl`` (iterazioni = esempi,
batch 2), salva 8 checkpoint e sceglie il migliore sul dev con il punteggio
composito (``launch_fast_extract.sh`` -> ``eval_fast_extract.py``). Le varianti si
confrontano sul dev: i file ``eval/`` dei build devono essere identici (verificato
sugli hash del manifest). Il test resta chiuso: si esegue una sola volta, a parte,
sull'adapter scelto qui.

Uso:
  uv run python training/scripts/sweep_fast_extract.py plan
  uv run python training/scripts/sweep_fast_extract.py run [--only e20-base]
  uv run python training/scripts/sweep_fast_extract.py summary
  uv run python training/scripts/sweep_fast_extract.py constrained   # adapter scelto, vincolata
  uv run python training/scripts/sweep_fast_extract.py --experiment e21 run

La selezione resta in greedy come in E18; la decodifica vincolata si misura in
piu, sullo stesso dev, sull'adapter scelto (``--constrained`` di
``eval_fast_extract.py``).

Ambito: LOCAL_AUXILIARY_ENGINEERING_ONLY; il gate HOLD_PENDING_REAL_ANCHOR resta.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
BASE_CONFIG = ROOT / "training" / "configs" / "mlx" / "fast-extract-lora-bf16.yaml"
RUNS = ROOT / "local-data" / "fast-extract" / "runs"


@dataclass(frozen=True)
class Variant:
    name: str
    build: Path
    learning_rate: float
    note: str


E20_VARIANTS = (
    Variant(
        "e20-base",
        ROOT / "local-data" / "fast-extract" / "build-e20",
        1.0e-4,
        "ricetta di E18 sui dati E20",
    ),
    Variant(
        "e20-taskweights",
        ROOT / "local-data" / "fast-extract" / "build-e20-taskweights",
        1.0e-4,
        "conteggi e relazioni silver ripetuti 2 volte (--silver-upsample)",
    ),
    Variant(
        "e20-taskweights-lr2e-4",
        ROOT / "local-data" / "fast-extract" / "build-e20-taskweights",
        2.0e-4,
        "come e20-taskweights, lr di picco doppio",
    ),
)

E21_VARIANTS = (
    Variant(
        "e21-base",
        ROOT / "local-data" / "fast-extract" / "build-e21",
        1.0e-4,
        "ricetta di E18 sui dati E21 (silver v1.4)",
    ),
    Variant(
        "e21-taskweights",
        ROOT / "local-data" / "fast-extract" / "build-e21-taskweights",
        1.0e-4,
        "conteggi e relazioni silver ripetuti 2 volte (--silver-upsample)",
    ),
    Variant(
        "e21-taskweights-lr2e-4",
        ROOT / "local-data" / "fast-extract" / "build-e21-taskweights",
        2.0e-4,
        "come e21-taskweights, lr di picco doppio",
    ),
)

EXPERIMENTS: dict[str, tuple[Variant, ...]] = {"e20": E20_VARIANTS, "e21": E21_VARIANTS}
ALL_VARIANTS = tuple(v.name for variants in EXPERIMENTS.values() for v in variants)


def sweep_dir(experiment: str) -> Path:
    return ROOT / "local-data" / "fast-extract" / f"sweep-{experiment}"


def train_examples(build: Path) -> int:
    manifest = json.loads((build / "manifest.json").read_text(encoding="utf-8"))
    return int(manifest["files"]["train.jsonl"]["examples"])


def config_for(variant: Variant) -> dict[str, Any]:
    """Config MLX della variante: 2 epoche, 8 checkpoint, scheduler in aggiornamenti."""

    config = yaml.safe_load(BASE_CONFIG.read_text(encoding="utf-8"))
    examples = train_examples(variant.build)
    batch = int(config["batch_size"])
    accumulation = int(config["grad_accumulation_steps"])
    iters = 2 * examples // batch
    updates = iters // accumulation
    config["data"] = str(variant.build.relative_to(ROOT))
    config["iters"] = iters
    config["learning_rate"] = variant.learning_rate
    config["lr_schedule"] = {
        "name": "cosine_decay",
        "warmup": max(1, round(0.03 * updates)),
        "warmup_init": 1.0e-7,
        "arguments": [variant.learning_rate, updates, variant.learning_rate / 10],
    }
    # Multiplo dell'accumulo: la replica PyTorch di Colab salva e riprende solo a fine
    # accumulo (mlx-lm accetta anche il resto, ma il checkpoint non sarebbe riprendibile).
    config["save_every"] = max(accumulation, iters // 8 // accumulation * accumulation)
    config["steps_per_eval"] = config["save_every"]
    config["adapter_path"] = str((RUNS / variant.name / "adapter").relative_to(ROOT))
    return config


def eval_hashes(build: Path) -> dict[str, str]:
    manifest = json.loads((build / "manifest.json").read_text(encoding="utf-8"))
    return {
        name: info["sha256"]
        for name, info in manifest["files"]["eval"].items()
        if name.startswith("dev-")
    }


def check_same_dev(variants: tuple[Variant, ...]) -> None:
    reference = eval_hashes(variants[0].build)
    for variant in variants[1:]:
        if eval_hashes(variant.build) != reference:
            raise SystemExit(f"{variant.name}: file di sviluppo diversi da {variants[0].name}")


def plan(experiment: str) -> int:
    sweep, variants = sweep_dir(experiment), EXPERIMENTS[experiment]
    sweep.mkdir(parents=True, exist_ok=True)
    check_same_dev(variants)
    rows = []
    for variant in variants:
        config = config_for(variant)
        path = sweep / f"{variant.name}.yaml"
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        rows.append(
            {
                "variant": variant.name,
                "config": str(path.relative_to(ROOT)),
                "build": str(variant.build.relative_to(ROOT)),
                "train_examples": train_examples(variant.build),
                "iters": config["iters"],
                "learning_rate": variant.learning_rate,
                "note": variant.note,
            }
        )
    (sweep / "plan.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(rows, indent=2))
    return 0


def run(experiment: str, only: str | None) -> int:
    plan(experiment)
    sweep = sweep_dir(experiment)
    for variant in EXPERIMENTS[experiment]:
        if only and variant.name != only:
            continue
        if (RUNS / variant.name / "selection" / "selection.json").is_file():
            print(f"{variant.name}: gia completata, salto", flush=True)
            continue
        env = {
            **os.environ,
            "CONFIG": str(sweep / f"{variant.name}.yaml"),
            "BUILD": str(variant.build),
            "RUN_ID": variant.name,
        }
        print(f"{variant.name}: training e selezione", flush=True)
        subprocess.run(
            [str(ROOT / "training" / "scripts" / "launch_fast_extract.sh")],
            cwd=ROOT,
            env=env,
            check=True,
        )
    return summary(experiment)


def summary(experiment: str) -> int:
    rows: dict[str, Any] = {}
    for variant in EXPERIMENTS[experiment]:
        path = RUNS / variant.name / "selection" / "selection.json"
        if not path.is_file():
            rows[variant.name] = {"status": "non eseguita"}
            continue
        selection = json.loads(path.read_text(encoding="utf-8"))
        chosen = str(selection["selected"])
        report_path = RUNS / variant.name / "selection" / chosen / "report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        rows[variant.name] = {
            "selected_checkpoint": chosen,
            "composite": selection["composite"][chosen],
            "base_composite": selection["composite"].get("base"),
            "composite_real": report.get("composite_real"),
            "per_task_f1": {
                task: round(float(values["main"]["f1"]), 4)
                for task, values in report["per_task"].items()
            },
            "json_valid_rate": report["json_valid_rate"],
            "unsupported_mention_rate": report["unsupported_mention_rate"],
        }
    done = {k: v for k, v in rows.items() if "composite" in v}
    best = max(done, key=lambda k: done[k]["composite"]) if done else None
    out = {
        "variants": rows,
        "best_on_dev": best,
        "rule": "punteggio composito sullo stesso sviluppo; il test si esegue una volta, a parte",
    }
    sweep = sweep_dir(experiment)
    sweep.mkdir(parents=True, exist_ok=True)
    (sweep / "summary.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


def constrained(experiment: str, variant_name: str | None) -> int:
    """Dev dell'adapter scelto con la decodifica vincolata (misura in piu, non selezione)."""

    summary_path = sweep_dir(experiment) / "summary.json"
    best = variant_name or json.loads(summary_path.read_text(encoding="utf-8"))["best_on_dev"]
    variant = next(v for v in EXPERIMENTS[experiment] if v.name == best)
    adapter = RUNS / variant.name / "selection" / "selected-adapter"
    if not adapter.is_dir():
        raise SystemExit(f"{best}: nessun adapter scelto (la base resta migliore?)")
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "training" / "scripts" / "eval_fast_extract.py"),
            "--model",
            str(ROOT / "models" / "local" / "minicpm5-2b-bf16"),
            "--build",
            str(variant.build),
            "--adapter",
            str(adapter),
            "--constrained",
            "--out",
            str(RUNS / variant.name / "selection-constrained"),
        ],
        cwd=ROOT,
        check=True,
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--experiment", choices=sorted(EXPERIMENTS), default="e20")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--only", default=None, choices=ALL_VARIANTS)
    sub.add_parser("summary")
    constrained_parser = sub.add_parser("constrained")
    constrained_parser.add_argument("--variant", default=None, choices=ALL_VARIANTS)
    args = parser.parse_args()
    names = {v.name for v in EXPERIMENTS[args.experiment]}
    chosen = getattr(args, "only", None) or getattr(args, "variant", None)
    if chosen and chosen not in names:
        parser.error(f"{chosen} non e una variante di {args.experiment}")
    if args.command == "plan":
        return plan(args.experiment)
    if args.command == "run":
        return run(args.experiment, args.only)
    if args.command == "constrained":
        return constrained(args.experiment, args.variant)
    return summary(args.experiment)


if __name__ == "__main__":
    sys.exit(main())
