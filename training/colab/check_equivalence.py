#!/usr/bin/env python3
"""Verifica sul Mac che ``train_lora_torch.py`` riproduca mlx-lm.

Richiede un ambiente con mlx, mlx-lm, torch e transformers (non l'ambiente del
progetto, che non ha torch). Controlli:

1. tokenizzazione: ``tokenize_record`` contro ``ChatDataset`` di mlx-lm su tutti gli
   esempi; l'impronta calcolata da mlx-lm va nel manifest della lane;
2. batch: ``batch_plan`` + ``collate`` contro ``iterate_batches`` guidato come in
   ``trainer.train`` (valutazioni comprese), oltre il cambio d'epoca;
3. scheduler: ``learning_rate_at`` contro ``build_schedule``;
4. ottimizzatore: ``MlxAdamW`` contro ``mlx.optimizers.AdamW`` con lo scheduler;
5. loss: stesso batch e stessi pesi LoRA (B non nullo) in MLX e in torch;
6. formato: adapter salvato da torch caricato da ``mlx_lm`` con pesi identici.

Uso:
  <venv>/bin/python training/colab/check_equivalence.py --model models/local/minicpm5-2b-bf16 \\
    --data local-data/fast-extract/build --config training/configs/mlx/fast-extract-lora-bf16.yaml \\
    --out <fingerprint.json>
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import train_lora_torch as tl


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'OK' if ok else 'FAIL'}] {name}{': ' + detail if detail else ''}", flush=True)
    if not ok:
        raise SystemExit(1)


def mlx_datasets(model_dir: Path, data_dir: Path, config: dict[str, Any]) -> tuple[Any, Any, Any]:
    from mlx_lm.tokenizer_utils import load as load_tokenizer
    from mlx_lm.tuner.datasets import CacheDataset, create_dataset

    tokenizer = load_tokenizer(Path(model_dir))
    ns = argparse.Namespace(**config)
    train = CacheDataset(create_dataset(tl.read_jsonl(data_dir / "train.jsonl"), tokenizer, ns))
    valid = CacheDataset(create_dataset(tl.read_jsonl(data_dir / "valid.jsonl"), tokenizer, ns))
    return tokenizer, train, valid


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--plan-iters", type=int, default=6410)
    parser.add_argument("--device", default="mps")
    parser.add_argument(
        "--tokenization-only",
        action="store_true",
        help="solo il controllo 1 e l'impronta (nuovo build; basta l'ambiente del progetto)",
    )
    args = parser.parse_args()

    from transformers import AutoTokenizer

    config = tl.load_config(args.config)

    # 1. Tokenizzazione.
    tic = time.time()
    _, mlx_train, mlx_valid = mlx_datasets(args.model, args.data, config)
    mlx_items = {
        "train": [mlx_train[i] for i in range(len(mlx_train))],
        "valid": [mlx_valid[i] for i in range(len(mlx_valid))],
    }
    hf = AutoTokenizer.from_pretrained(str(args.model))
    thinking = tl.mlx_enable_thinking(hf)
    ours = {
        split: [
            tl.tokenize_record(hf, r, bool(config["mask_prompt"]), thinking)
            for r in tl.read_jsonl(args.data / f"{split}.jsonl")
        ]
        for split in ("train", "valid")
    }
    fingerprint = {s: tl.tokenization_fingerprint(mlx_items[s]) for s in mlx_items}
    for split in ("train", "valid"):
        same = [
            list(a[0]) == list(b[0]) and a[1] == b[1]
            for a, b in zip(mlx_items[split], ours[split], strict=True)
        ]
        check(
            f"tokenizzazione {split}",
            all(same),
            f"{sum(same)}/{len(same)} identici, {time.time() - tic:.0f}s",
        )
    check("impronta", fingerprint == {s: tl.tokenization_fingerprint(ours[s]) for s in ours})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {
                **fingerprint,
                "computed_by": "mlx_lm.tuner.datasets.ChatDataset (mask_prompt)",
                "examples": {s: len(mlx_items[s]) for s in mlx_items},
                "tokens": {s: sum(len(t) for t, _ in mlx_items[s]) for s in mlx_items},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    if args.tokenization_only:
        # I controlli 2-6 non dipendono dal contenuto dei dati: restano quelli del primo build.
        return 0  # check() esce gia al primo FAIL

    import mlx.core as mx
    import mlx.optimizers as optim
    import torch
    from mlx_lm.tuner.trainer import iterate_batches
    from mlx_lm.tuner.utils import build_schedule

    # 2. Batch e valutazioni, guidati come trainer.train.
    records = {s: tl.read_jsonl(args.data / f"{s}.jsonl") for s in ("train", "valid")}
    train_b = tl.make_batches(records["train"], int(config["batch_size"]))
    val_b = tl.make_batches(records["valid"], int(config["batch_size"]))
    plan_config = {**config, "iters": int(config["iters"])}
    plan = tl.batch_plan(len(train_b), len(val_b), plan_config)
    np.random.seed(int(config["seed"]))
    max_len = int(config["max_seq_length"])
    generator = iterate_batches(mlx_train, int(config["batch_size"]), max_len, loop=True)
    mismatches = evaluations = 0
    for it, (batch, lengths) in zip(range(1, args.plan_iters + 1), generator, strict=False):
        planned = next(plan)
        ours_batch, ours_bounds = tl.collate(
            [ours["train"][j] for j in train_b[planned.train_batch]], max_len
        )
        mismatches += not (
            np.array_equal(np.array(batch), ours_batch)
            and np.array_equal(np.array(lengths), ours_bounds)
        )
        iters = int(config["iters"])
        if it == 1 or it % int(config["steps_per_eval"]) == 0 or it == iters:
            evaluations += 1
            val_gen = iterate_batches(mlx_valid, int(config["batch_size"]), max_len)
            mlx_val = [
                np.array(b)
                for _, (b, _) in zip(range(int(config["val_batches"])), val_gen, strict=False)
            ]
            ours_val = [
                tl.collate([ours["valid"][j] for j in val_b[i]], max_len)[0]
                for i in planned.val_batches or ()
            ]
            mismatches += len(mlx_val) != len(ours_val) or not all(
                np.array_equal(a, b) for a, b in zip(mlx_val, ours_val, strict=True)
            )
        elif planned.val_batches is not None:
            mismatches += 1
    check(
        "batch e valutazioni",
        mismatches == 0,
        f"{args.plan_iters} iterazioni, {evaluations} valutazioni, epoche {len(train_b)} batch",
    )

    # 3. Scheduler.
    schedule = build_schedule(config["lr_schedule"])
    diffs = [
        abs(float(schedule(mx.array(k))) - tl.learning_rate_at(k, config)) for k in range(0, 1700)
    ]
    check(
        "scheduler",
        max(diffs) < 1e-9 + 1e-6 * float(config["learning_rate"]),
        f"max diff {max(diffs):.2e}",
    )

    # 4. Ottimizzatore.
    rng = np.random.default_rng(0)
    shapes = {"a": (64, 8), "b": (8, 48)}
    init = {k: rng.standard_normal(s).astype(np.float32) for k, s in shapes.items()}
    grads = [
        {k: rng.standard_normal(s).astype(np.float32) for k, s in shapes.items()} for _ in range(70)
    ]
    options = (config.get("optimizer_config") or {}).get("adamw", {})
    mlx_opt = optim.AdamW(learning_rate=schedule, **options)
    mlx_params = {k: mx.array(v) for k, v in init.items()}
    torch_params = {k: torch.nn.Parameter(torch.tensor(v)) for k, v in init.items()}
    torch_opt = tl.MlxAdamW(torch_params, options)
    for g in grads:
        mlx_params = mlx_opt.apply_gradients({k: mx.array(v) for k, v in g.items()}, mlx_params)
        for k, p in torch_params.items():
            p.grad = torch.tensor(g[k])
        torch_opt.step(tl.learning_rate_at(torch_opt.updates, config))
    diff = max(
        float(np.abs(np.array(mlx_params[k]) - torch_params[k].detach().numpy()).max())
        for k in shapes
    )
    check("ottimizzatore", diff < 1e-6, f"max diff {diff:.2e} dopo 70 aggiornamenti")

    # 5. Loss sullo stesso batch con gli stessi pesi LoRA, in bf16 e in float32.
    # Pesi di scala realistica: A come l'inizializzazione, B piccolo e non nullo
    # (pesi enormi rendono il modello caotico e misurano solo l'arrotondamento).
    import gc

    from mlx.utils import tree_flatten
    from mlx_lm import load
    from mlx_lm.tuner.trainer import default_loss
    from mlx_lm.tuner.utils import linear_to_lora_layers
    from transformers import AutoModelForCausalLM

    lora_cfg = {**config["lora_parameters"], "dropout": 0.0}
    probe = [tl.collate([ours["train"][j] for j in train_b[i]], max_len) for i in range(4)]
    mlx_model, _ = load(str(args.model))
    mlx_model.freeze()
    linear_to_lora_layers(mlx_model, int(config["num_layers"]), lora_cfg)
    weights = {}
    for name, value in tree_flatten(mlx_model.trainable_parameters()):
        if name.endswith("lora_a"):
            bound = 1 / np.sqrt(value.shape[0])
            weights[name] = rng.uniform(-bound, bound, value.shape).astype(np.float32)
        else:
            weights[name] = (rng.standard_normal(value.shape) * 5e-3).astype(np.float32)
    mlx_model.load_weights([(k, mx.array(v)) for k, v in weights.items()], strict=False)
    mlx_model.eval()
    mlx_losses: dict[str, list[tuple[float, int]]] = {}
    for dtype_name, dtype in (("bf16", None), ("fp32", mx.float32)):
        if dtype is not None:
            mlx_model.set_dtype(dtype)
        mlx_losses[dtype_name] = [
            tuple(float(v) for v in default_loss(mlx_model, mx.array(b), mx.array(bd)))
            for b, bd in probe
        ]
    del mlx_model
    gc.collect()
    mx.clear_cache()

    for dtype_name, dtype, device in (
        ("bf16", torch.bfloat16, args.device),
        ("fp32", torch.float32, "cpu"),
    ):
        torch_model = AutoModelForCausalLM.from_pretrained(
            str(args.model), dtype=dtype, attn_implementation="sdpa"
        ).to(device)
        torch_model.requires_grad_(False)
        params = tl.attach_lora(
            torch_model, {**config, "lora_parameters": lora_cfg}, torch.Generator().manual_seed(0)
        )
        check(f"chiavi LoRA ({dtype_name})", set(params) == set(weights), f"{len(params)} tensori")
        with torch.no_grad():
            for k, p in params.items():
                p.copy_(torch.tensor(weights[k]))
        torch_model.eval()
        tolerance = 2e-2 if dtype_name == "bf16" else 5e-3
        for index, (batch, bounds) in enumerate(probe):
            with torch.no_grad():
                t_loss, t_toks = tl.batch_loss(torch_model, *tl.to_device(batch, bounds, device))
            m_loss, m_toks = mlx_losses[dtype_name][index]
            rel = abs(m_loss - float(t_loss)) / m_loss
            check(
                f"loss {dtype_name} batch {index}",
                int(m_toks) == int(t_toks) and rel < tolerance,
                f"mlx {m_loss:.5f}, torch {float(t_loss):.5f}, rel {rel:.1e}, token {int(t_toks)}",
            )
        del torch_model
        gc.collect()

    # 6. Formato dell'adapter.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "0000001_adapters.safetensors"
        tl.save_adapter(params, path)
        reloaded = dict(mx.load(str(path)).items())
        same = all(np.array_equal(np.array(reloaded[k]), weights[k]) for k in weights)
        check("adapter nel formato mlx-lm", same and set(reloaded) == set(weights))
    return 0


if __name__ == "__main__":
    sys.exit(main())
