#!/usr/bin/env python3
"""Backend PyTorch (CUDA) delle configurazioni LoRA di mlx-lm: lane Colab di N-Truth.

Esegue lo stesso esperimento di ``python -m mlx_lm lora -c <config>`` su una GPU
NVIDIA, senza una seconda definizione del training:

- stessa config YAML e stessi ``train.jsonl``/``valid.jsonl`` (hash verificati);
- stessa tokenizzazione di ``mlx_lm.tuner.datasets.ChatDataset`` (chat template
  del modello, prompt mascherato), controllata con un'impronta calcolata sul Mac
  dal codice di mlx-lm;
- stessi batch nello stesso ordine: replica di ``iterate_batches`` e del
  generatore numpy globale, comprese le estrazioni fatte dalle valutazioni;
- stesso LoRA (``lora_a`` in x r, ``lora_b`` r x out, ``scale``, dropout
  sull'ingresso, ramo LoRA in float32), stessa loss (token della risposta, media
  per micro-batch, gradienti mediati sull'accumulo), stesso AdamW di MLX (senza
  bias correction) e stesso scheduler contato in aggiornamenti;
- adapter salvati nel formato di mlx-lm (chiavi, forme, float32,
  ``adapter_config.json``): la selezione canonica gira sul Mac senza conversioni.

Differenze dichiarate, solo numeriche: kernel CUDA invece di Metal, logits
calcolati solo sulle posizioni della risposta e cross-entropy in float32,
inizializzazione di ``lora_a`` e maschere di dropout dal generatore di PyTorch
(stessa distribuzione di MLX). Durante il training si scrivono solo i checkpoint
numerati; ``adapters.safetensors`` si scrive alla fine.

Ripresa: a ogni checkpoint si salva lo stato completo (momenti dell'ottimizzatore,
contatori, stato casuale); i pesi LoRA sono nel checkpoint numerato e i batch si
ricostruiscono dal seed.

Uso (Colab, vedi ``fast_extract_colab.ipynb``):
  python train_lora_torch.py --config fast-extract-lora-bf16.yaml --data <dir jsonl> \\
    --model <snapshot MiniCPM5-2B> --adapter-path <run>/adapter --data-manifest manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

BACKEND_VERSION = "ntruth-torch-lora/1.0.0"
REQUIRED_KEYS = (
    "fine_tune_type",
    "optimizer",
    "mask_prompt",
    "num_layers",
    "batch_size",
    "grad_accumulation_steps",
    "iters",
    "learning_rate",
    "lora_parameters",
    "max_seq_length",
    "grad_checkpoint",
    "steps_per_report",
    "steps_per_eval",
    "val_batches",
    "save_every",
    "seed",
)
#: Allineamento del padding di ``mlx_lm.tuner.trainer.iterate_batches``.
PAD_TO = 32

# ---------------------------------------------------------------------------
# Parti pure (niente torch): testate contro mlx-lm sul Mac.
# ---------------------------------------------------------------------------


def load_config(path: Path) -> dict[str, Any]:
    import yaml  # type: ignore[import-untyped]

    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    missing = [key for key in REQUIRED_KEYS if key not in config]
    if missing:
        raise SystemExit(f"config senza {missing}")
    if config["fine_tune_type"] != "lora":
        raise SystemExit("backend limitato a fine_tune_type: lora")
    if str(config["optimizer"]).lower() != "adamw":
        raise SystemExit("backend limitato a optimizer: adamw")
    schedule = config.get("lr_schedule")
    if schedule and schedule.get("name") != "cosine_decay":
        raise SystemExit("backend limitato a lr_schedule cosine_decay (con warmup opzionale)")
    return config


def learning_rate_at(update: int, config: dict[str, Any]) -> float:
    """Valore dello scheduler di mlx-lm all'aggiornamento ``update`` (contato da 0).

    Replica ``mlx_lm.tuner.utils.build_schedule``: warmup lineare da ``warmup_init``
    per ``warmup`` passi, poi ``cosine_decay(init, decay_steps, end)`` dal passo
    ``warmup + 1``. MLX valuta lo scheduler sul contatore prima dell'incremento.
    """

    schedule = config.get("lr_schedule")
    if not schedule:
        return float(config["learning_rate"])
    init, decay_steps, end = (float(v) for v in schedule["arguments"])

    def cosine(step: int) -> float:
        s = min(step, decay_steps)
        return end + 0.5 * (1.0 + math.cos(math.pi / decay_steps * s)) * (init - end)

    warmup = int(schedule.get("warmup", 0))
    if not warmup:
        return cosine(update)
    if update < warmup + 1:
        start = float(schedule.get("warmup_init", 0.0))
        return min(update, warmup) * ((init - start) / warmup) + start
    return cosine(update - (warmup + 1))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Come mlx-lm: una riga, un record (mai ``splitlines``: U+2028 nei testi)."""

    with path.open(encoding="utf-8") as reader:
        return [json.loads(line) for line in reader]


def mlx_enable_thinking(tokenizer: Any) -> bool:
    """``TokenizerWrapper.has_thinking`` di mlx-lm, che lo passa a ogni chat template.

    mlx-lm aggiunge ``enable_thinking=has_thinking`` quando il chiamante non lo
    indica: per MiniCPM5 il prompt usato per mascherare termina con ``<think>\\n``.
    """

    if getattr(tokenizer, "init_kwargs", {}).get("chat_template_type"):
        raise SystemExit("chat_template_type personalizzato di mlx-lm non replicato")
    vocab = tokenizer.get_vocab()
    pairs = (
        ("<think>", "</think>"),
        ("<longcat_think>", "</longcat_think>"),
        ("<|channel>", "<channel|>"),
    )
    return any(start in vocab and end in vocab for start, end in pairs)


def tokenize_record(
    tokenizer: Any, record: dict[str, Any], mask_prompt: bool, enable_thinking: bool
) -> tuple[list[int], int]:
    """Replica ``ChatDataset.process`` passato per ``TokenizerWrapper`` di mlx-lm."""

    messages = record["messages"]
    tools = record.get("tools")
    tokens = tokenizer.apply_chat_template(
        messages, tools=tools, tokenize=True, return_dict=False, enable_thinking=enable_thinking
    )
    if not mask_prompt:
        return list(tokens), 0
    add_generation_prompt = messages[-1].get("role") == "assistant"
    prompt = tokenizer.apply_chat_template(
        messages[:-1],
        tools=tools,
        tokenize=True,
        return_dict=False,
        add_generation_prompt=add_generation_prompt,
        enable_thinking=enable_thinking,
    )
    return list(tokens), len(prompt)


def tokenization_fingerprint(items: Sequence[tuple[Sequence[int], int]]) -> str:
    digest = hashlib.sha256()
    for tokens, offset in items:
        digest.update(json.dumps([offset, list(tokens)], separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def make_batches(records: Sequence[dict[str, Any]], batch_size: int) -> list[list[int]]:
    """Batch di ``iterate_batches`` con ``CacheDataset``.

    mlx-lm ordina per ``CacheDataset.itemlen``, cioe ``len`` del record grezzo
    (numero di chiavi del dizionario), non per numero di token: con record che
    hanno tutti le stesse chiavi l'ordine resta quello del file. Si replica il
    comportamento, non l'intenzione.
    """

    if len(records) < batch_size:
        raise SystemExit(f"servono almeno {batch_size} esempi, presenti {len(records)}")
    order = sorted(range(len(records)), key=lambda i: len(records[i]))
    return [order[i : i + batch_size] for i in range(0, len(order) - batch_size + 1, batch_size)]


@dataclass(frozen=True)
class PlannedStep:
    iteration: int
    train_batch: int
    val_batches: tuple[int, ...] | None


def batch_plan(n_train: int, n_val: int, config: dict[str, Any]) -> Iterator[PlannedStep]:
    """Sequenza di batch e di valutazioni di ``mlx_lm.tuner.trainer.train``.

    ``mlx_lm.lora.run`` fa ``np.random.seed(seed)``; poi ogni epoca di training e
    ogni valutazione estraggono una permutazione dal generatore globale, nell'ordine
    del ciclo: prima il batch dell'iterazione, poi l'eventuale valutazione.
    """

    rng = np.random.RandomState(int(config["seed"]))
    iters = int(config["iters"])
    per_eval = int(config["steps_per_eval"])
    val_count = int(config["val_batches"])
    permutation: np.ndarray | None = None
    position = n_train
    for it in range(1, iters + 1):
        if position == n_train:
            permutation, position = rng.permutation(n_train), 0
        assert permutation is not None
        train_batch = int(permutation[position])
        position += 1
        val = None
        if n_val and (it == 1 or it % per_eval == 0 or it == iters):
            chosen = rng.permutation(n_val)
            val = tuple(int(i) for i in (chosen if val_count == -1 else chosen[:val_count]))
        yield PlannedStep(it, train_batch, val)


def collate(
    items: Sequence[tuple[Sequence[int], int]], max_seq_length: int
) -> tuple[np.ndarray, np.ndarray]:
    """Padding e troncamento di ``iterate_batches``: (token, [inizio risposta, lunghezza])."""

    lengths = [len(tokens) for tokens, _ in items]
    if max(lengths) > max_seq_length:
        print(
            f"[WARNING] Some sequences are longer than {max_seq_length} tokens. "
            f"The longest sentence {max(lengths)} will be truncated to {max_seq_length}."
        )
    width = min(1 + PAD_TO * ((max(lengths) + PAD_TO - 1) // PAD_TO), max_seq_length)
    batch = np.zeros((len(items), width), np.int32)
    bounds = np.zeros((len(items), 2), np.int64)
    for row, (tokens, offset) in enumerate(items):
        size = min(len(tokens), max_seq_length)
        batch[row, :size] = tokens[:size]
        bounds[row] = (offset, size)
    return batch, bounds


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as reader:
        for chunk in iter(lambda: reader.read(1 << 22), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_data(data_dir: Path, manifest_path: Path) -> dict[str, str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    hashes = {}
    for name in ("train.jsonl", "valid.jsonl"):
        actual = sha256_file(data_dir / name)
        expected = manifest["files"][name]["sha256"]
        if actual != expected:
            raise SystemExit(f"{name}: sha256 {actual} diverso dal manifest {expected}")
        hashes[name] = actual
    return hashes


def verify_model(model_dir: Path, provenance_path: Path) -> str:
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    for entry in provenance["files"]:
        path = model_dir / entry["path"]
        if not path.is_file():
            raise SystemExit(f"modello incompleto: manca {entry['path']}")
        if path.stat().st_size != entry["size_bytes"] or sha256_file(path) != entry["sha256"]:
            raise SystemExit(f"modello alterato: {entry['path']}")
    return str(provenance["revision"])


# ---------------------------------------------------------------------------
# Parte torch.
# ---------------------------------------------------------------------------


def lora_linear_class() -> Any:
    import torch
    from torch import nn

    class LoRALinear(nn.Module):
        """``mlx_lm.tuner.lora.LoRALinear``: y = linear(x) + scale * (drop(x) @ A) @ B."""

        def __init__(
            self, linear: nn.Linear, rank: int, scale: float, dropout: float, generator: Any
        ) -> None:
            super().__init__()
            self.linear = linear
            self.dropout = nn.Dropout(p=dropout)
            self.scale = scale
            bound = 1 / math.sqrt(linear.in_features)
            lora_a = torch.empty(linear.in_features, rank, dtype=torch.float32)
            lora_a.uniform_(-bound, bound, generator=generator)
            device = linear.weight.device
            self.lora_a = nn.Parameter(lora_a.to(device))
            self.lora_b = nn.Parameter(
                torch.zeros(rank, linear.out_features, dtype=torch.float32, device=device)
            )

        def forward(self, x: Any) -> Any:
            y = self.linear(x)
            z = (self.dropout(x).to(torch.float32) @ self.lora_a) @ self.lora_b
            return y + (self.scale * z).to(x.dtype)

    return LoRALinear


def attach_lora(model: Any, config: dict[str, Any], generator: Any) -> dict[str, Any]:
    """Sostituisce ogni ``nn.Linear`` dei blocchi scelti, come ``linear_to_lora_layers``."""

    from torch import nn

    lora_linear = lora_linear_class()
    params = config["lora_parameters"]
    layers = model.model.layers
    num_layers = int(config["num_layers"])
    if num_layers > len(layers):
        raise SystemExit(f"num_layers {num_layers} > {len(layers)} layer del modello")
    start = len(layers) - max(num_layers, 0) if num_layers > 0 else 0
    for index in range(start, len(layers)):
        layer = layers[index]
        targets = [(n, m) for n, m in layer.named_modules() if isinstance(m, nn.Linear)]
        for name, module in targets:
            parent_name, _, child = name.rpartition(".")
            parent = layer.get_submodule(parent_name) if parent_name else layer
            setattr(
                parent,
                child,
                lora_linear(
                    module,
                    int(params["rank"]),
                    float(params["scale"]),
                    float(params["dropout"]),
                    generator,
                ),
            )
    return {name: p for name, p in model.named_parameters() if p.requires_grad}


class MlxAdamW:
    """``mlx.optimizers.AdamW``: decadimento dei pesi, poi Adam senza bias correction."""

    def __init__(self, params: dict[str, Any], options: dict[str, Any]) -> None:
        import torch

        self.params = params
        self.betas = tuple(float(b) for b in options.get("betas", (0.9, 0.999)))
        self.eps = float(options.get("eps", 1e-8))
        self.weight_decay = float(options.get("weight_decay", 0.01))
        self.bias_correction = bool(options.get("bias_correction", False))
        self.m = {k: torch.zeros_like(p) for k, p in params.items()}
        self.v = {k: torch.zeros_like(p) for k, p in params.items()}
        self.updates = 0

    def step(self, lr: float) -> None:
        import torch

        b1, b2 = self.betas
        with torch.no_grad():
            self.updates += 1
            for name, param in self.params.items():
                grad = param.grad
                if grad is None:
                    grad = torch.zeros_like(param)
                if self.weight_decay:
                    param.mul_(1 - lr * self.weight_decay)
                m, v = self.m[name], self.v[name]
                m.mul_(b1).add_(grad, alpha=1 - b1)
                v.mul_(b2).addcmul_(grad, grad, value=1 - b2)
                if self.bias_correction:
                    c1 = lr / (1 - b1**self.updates)
                    c2 = 1 / math.sqrt(1 - b2**self.updates)
                    param.sub_(c1 * m / (v.sqrt() * c2 + self.eps))
                else:
                    param.sub_(lr * m / (v.sqrt() + self.eps))

    def zero_grad(self) -> None:
        for param in self.params.values():
            param.grad = None


def batch_loss(model: Any, tokens: Any, bounds: Any) -> tuple[Any, Any]:
    """``mlx_lm.tuner.trainer.default_loss`` con i logits solo dove la maschera vale.

    La maschera replica mlx-lm alla lettera, compreso l'ultimo target (il token 0
    dopo la fine della sequenza, dentro il padding).
    """

    import torch

    inputs, targets = tokens[:, :-1], tokens[:, 1:]
    steps = torch.arange(1, targets.shape[1] + 1, device=tokens.device)
    mask = (steps >= bounds[:, 0:1]) & (steps <= bounds[:, 1:2])
    hidden = model.model(input_ids=inputs, use_cache=False).last_hidden_state
    logits = model.lm_head(hidden[mask]).float()
    ntoks = mask.sum()
    loss = torch.nn.functional.cross_entropy(logits, targets[mask], reduction="sum") / ntoks
    return loss, ntoks


def to_device(batch: np.ndarray, bounds: np.ndarray, device: str) -> tuple[Any, Any]:
    import torch

    return (
        torch.from_numpy(batch.astype(np.int64)).to(device),
        torch.from_numpy(bounds).to(device),
    )


def evaluate(model: Any, batches: list[tuple[np.ndarray, np.ndarray]], device: str) -> float:
    import torch

    model.eval()
    total, count = 0.0, 0
    with torch.no_grad():
        for batch, bounds in batches:
            loss, ntoks = batch_loss(model, *to_device(batch, bounds, device))
            total += float(loss) * int(ntoks)
            count += int(ntoks)
    model.train()
    return total / count


def atomic_write(path: Path, write: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    write(tmp)
    os.replace(tmp, path)


def save_adapter(params: dict[str, Any], path: Path) -> str:
    """Pesi LoRA con le chiavi di mlx-lm (``model.layers.N.<modulo>.lora_a``), float32."""

    import torch
    from safetensors.torch import save_file

    tensors = {
        name: p.detach().to("cpu", dtype=torch.float32).contiguous() for name, p in params.items()
    }
    atomic_write(path, lambda tmp: save_file(tensors, str(tmp)))
    return sha256_file(path)


def peak_memory_gb(device: str) -> float:
    import torch

    if device.startswith("cuda"):
        return torch.cuda.max_memory_allocated() / 1e9
    if device == "mps":
        return torch.mps.driver_allocated_memory() / 1e9
    return 0.0


def library_versions() -> dict[str, str]:
    import tokenizers  # type: ignore[import-untyped]
    import torch
    import transformers

    info = {
        "python": platform.python_version(),
        "torch": torch.__version__,
        "transformers": transformers.__version__,
        "tokenizers": tokenizers.__version__,
        "numpy": np.__version__,
    }
    if torch.cuda.is_available():
        info["cuda"] = str(torch.version.cuda)
        info["gpu"] = torch.cuda.get_device_name(0)
    return info


def check_device(device: str) -> None:
    import torch

    if device.startswith("cuda"):
        if not torch.cuda.is_available():
            raise SystemExit("nessuna GPU CUDA: scegliere un runtime A100 o L4")
        major, _ = torch.cuda.get_device_capability(0)
        if major < 8:
            raise SystemExit(
                f"{torch.cuda.get_device_name(0)} non ha bf16 nativo: usare A100, L4 o H100"
            )
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    elif device == "mps" and not torch.backends.mps.is_available():
        raise SystemExit("MPS non disponibile")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True, help="cartella con train/valid.jsonl")
    parser.add_argument("--model", type=Path, required=True, help="snapshot Hugging Face")
    parser.add_argument("--adapter-path", type=Path, required=True)
    parser.add_argument("--data-manifest", type=Path, default=None)
    parser.add_argument("--model-provenance", type=Path, default=None)
    parser.add_argument(
        "--expect-fingerprint",
        type=Path,
        default=None,
        help="JSON con l'impronta della tokenizzazione calcolata da mlx-lm",
    )
    parser.add_argument("--resume", choices=("auto", "never"), default="auto")
    parser.add_argument("--device", default="cuda")
    parser.add_argument(
        "--stop-after",
        type=int,
        default=None,
        help="solo per test: interrompe dopo l'iterazione indicata",
    )
    for key in (
        "iters",
        "save_every",
        "steps_per_eval",
        "val_batches",
        "steps_per_report",
        "grad_accumulation_steps",
    ):
        parser.add_argument(
            "--" + key.replace("_", "-"),
            type=int,
            default=None,
            help="solo per smoke test: sovrascrive la config",
        )
    args = parser.parse_args()

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    check_device(args.device)
    config = load_config(args.config)
    overrides = {
        k: getattr(args, k)
        for k in (
            "iters",
            "save_every",
            "steps_per_eval",
            "val_batches",
            "steps_per_report",
            "grad_accumulation_steps",
        )
        if getattr(args, k) is not None
    }
    config.update(overrides)
    config_sha = sha256_file(args.config)
    data_hashes = (
        verify_data(args.data, args.data_manifest)
        if args.data_manifest
        else {n: sha256_file(args.data / n) for n in ("train.jsonl", "valid.jsonl")}
    )
    revision = verify_model(args.model, args.model_provenance) if args.model_provenance else None

    started = time.time()
    tokenizer = AutoTokenizer.from_pretrained(str(args.model))
    train_records = read_jsonl(args.data / "train.jsonl")
    val_records = read_jsonl(args.data / "valid.jsonl")
    mask_prompt = bool(config["mask_prompt"])
    thinking = mlx_enable_thinking(tokenizer)
    train_items = [tokenize_record(tokenizer, r, mask_prompt, thinking) for r in train_records]
    val_items = [tokenize_record(tokenizer, r, mask_prompt, thinking) for r in val_records]
    fingerprint = {
        "train": tokenization_fingerprint(train_items),
        "valid": tokenization_fingerprint(val_items),
    }
    print(f"Tokenizzazione: {time.time() - started:.1f}s, impronta {json.dumps(fingerprint)}")
    if args.expect_fingerprint:
        expected = json.loads(args.expect_fingerprint.read_text(encoding="utf-8"))
        expected = {k: expected[k] for k in ("train", "valid")}
        if expected != fingerprint:
            raise SystemExit(
                f"tokenizzazione diversa da mlx-lm: attesa {expected}, ottenuta {fingerprint}"
            )
        print("Tokenizzazione identica a mlx-lm sul Mac.")

    batch_size = int(config["batch_size"])
    max_len = int(config["max_seq_length"])
    train_batches = make_batches(train_records, batch_size)
    val_batches = make_batches(val_records, batch_size)

    torch.manual_seed(int(config["seed"]))
    generator = torch.Generator().manual_seed(int(config["seed"]))
    model = AutoModelForCausalLM.from_pretrained(
        str(args.model), dtype=torch.bfloat16, attn_implementation="sdpa"
    ).to(args.device)
    model.requires_grad_(False)
    model.config.use_cache = False
    params = attach_lora(model, config, generator)
    total = sum(p.numel() for p in model.parameters())
    trainable = sum(p.numel() for p in params.values())
    print(
        f"Trainable parameters: {100 * trainable / total:.3f}% "
        f"({trainable / 1e6:.3f}M/{total / 1e6:.3f}M)"
    )
    if config["grad_checkpoint"]:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    options = (config.get("optimizer_config") or {}).get("adamw", {})
    optimizer = MlxAdamW(params, options)

    adapter_path: Path = args.adapter_path
    resume_dir = adapter_path / "resume"
    resume_dir.mkdir(parents=True, exist_ok=True)
    run_dir = adapter_path.parent
    identity = {
        "backend": BACKEND_VERSION,
        "config_sha256": config_sha,
        "overrides": overrides,
        "data_sha256": data_hashes,
        "tokenization_fingerprint": fingerprint,
        "model_revision": revision,
    }
    start_it, trained_tokens, last_lr = 0, 0, learning_rate_at(0, config)
    states = sorted(resume_dir.glob("*_state.pt"))
    if states and args.resume == "auto":
        state = torch.load(states[-1], map_location="cpu", weights_only=False)
        if state["identity"] != identity:
            raise SystemExit(f"stato di ripresa di un altro run: {states[-1]}")
        weights = adapter_path / state["adapter_file"]
        if sha256_file(weights) != state["adapter_sha256"]:
            raise SystemExit(f"checkpoint {weights.name} diverso da quello registrato")
        from safetensors.torch import load_file

        saved = load_file(str(weights))
        with torch.no_grad():
            for name, param in params.items():
                param.copy_(saved[name].to(param.device))
                optimizer.m[name].copy_(state["m"][name].to(param.device))
                optimizer.v[name].copy_(state["v"][name].to(param.device))
        optimizer.updates = state["updates"]
        start_it, trained_tokens, last_lr = (
            state["iteration"],
            state["trained_tokens"],
            state["last_lr"],
        )
        torch.set_rng_state(state["torch_rng"])
        if args.device.startswith("cuda") and state.get("cuda_rng") is not None:
            torch.cuda.set_rng_state_all(state["cuda_rng"])
        if args.device == "mps" and state.get("mps_rng") is not None:
            torch.mps.set_rng_state(state["mps_rng"])
        print(f"Ripresa dall'iterazione {start_it} ({states[-1].name}).")
    elif any(adapter_path.glob("*_adapters.safetensors")):
        raise SystemExit(f"{adapter_path} contiene checkpoint senza stato di ripresa")

    adapter_config = {
        "adapter_path": str(adapter_path),
        "config": str(args.config),
        "data": str(args.data),
        "model": str(args.model),
        "train": True,
        "test": False,
        "resume_adapter_file": None,
        **{k: v for k, v in config.items() if k not in ("model", "data", "adapter_path")},
        "backend": {**identity, "versions": library_versions(), "device": args.device},
    }
    (adapter_path / "adapter_config.json").write_text(
        json.dumps(adapter_config, indent=4) + "\n", encoding="utf-8"
    )
    metrics_path = run_dir / "train-metrics.jsonl"

    def log(event: dict[str, Any]) -> None:
        with metrics_path.open("a", encoding="utf-8") as writer:
            writer.write(json.dumps(event) + "\n")

    iters = int(config["iters"])
    accum = int(config["grad_accumulation_steps"])
    report_every = int(config["steps_per_report"])
    save_every = int(config["save_every"])
    if save_every % accum:
        raise SystemExit("save_every deve essere multiplo di grad_accumulation_steps")
    print(f"Starting training..., iters: {iters}")
    model.train()
    if args.device.startswith("cuda"):
        torch.cuda.reset_peak_memory_stats()
    losses, n_tokens, steps, train_time = 0.0, 0, 0, 0.0
    for planned in batch_plan(len(train_batches), len(val_batches), config):
        it = planned.iteration
        if it <= start_it:
            continue
        tic = time.perf_counter()
        if planned.val_batches is not None:
            val_loss = evaluate(
                model,
                [
                    collate([val_items[j] for j in val_batches[i]], max_len)
                    for i in planned.val_batches
                ],
                args.device,
            )
            val_time = time.perf_counter() - tic
            print(f"Iter {it}: Val loss {val_loss:.3f}, Val took {val_time:.3f}s", flush=True)
            log({"iteration": it - 1, "val_loss": val_loss, "val_time": val_time})
            tic = time.perf_counter()

        batch, bounds = collate(
            [train_items[j] for j in train_batches[planned.train_batch]], max_len
        )
        loss, ntoks = batch_loss(model, *to_device(batch, bounds, args.device))
        (loss / accum).backward()
        if it % accum == 0:
            last_lr = learning_rate_at(optimizer.updates, config)
            optimizer.step(last_lr)
            optimizer.zero_grad()
        losses += loss.detach().item()
        n_tokens += int(ntoks)
        steps += 1
        train_time += time.perf_counter() - tic

        if it % report_every == 0 or it == iters:
            trained_tokens += n_tokens
            info = {
                "iteration": it,
                "train_loss": losses / steps,
                "learning_rate": last_lr,
                "iterations_per_second": steps / train_time,
                "tokens_per_second": n_tokens / train_time,
                "trained_tokens": trained_tokens,
                "peak_memory": peak_memory_gb(args.device),
            }
            print(
                f"Iter {it}: Train loss {info['train_loss']:.3f}, "
                f"Learning Rate {last_lr:.3e}, It/sec {info['iterations_per_second']:.3f}, "
                f"Tokens/sec {info['tokens_per_second']:.3f}, Trained Tokens {trained_tokens}, "
                f"Peak mem {info['peak_memory']:.3f} GB",
                flush=True,
            )
            log(info)
            losses, n_tokens, steps, train_time = 0.0, 0, 0, 0.0

        if it % save_every == 0:
            name = f"{it:07d}_adapters.safetensors"
            digest = save_adapter(params, adapter_path / name)
            state_path = resume_dir / f"{it:07d}_state.pt"
            state = {
                "identity": identity,
                "iteration": it,
                "updates": optimizer.updates,
                "trained_tokens": trained_tokens,
                "last_lr": last_lr,
                "adapter_file": name,
                "adapter_sha256": digest,
                "m": {k: t.detach().cpu() for k, t in optimizer.m.items()},
                "v": {k: t.detach().cpu() for k, t in optimizer.v.items()},
                "torch_rng": torch.get_rng_state(),
                "cuda_rng": torch.cuda.get_rng_state_all()
                if args.device.startswith("cuda")
                else None,
                "mps_rng": torch.mps.get_rng_state() if args.device == "mps" else None,
            }
            atomic_write(state_path, lambda tmp, state=state: torch.save(state, tmp))
            for old in resume_dir.glob("*_state.pt"):
                if old != state_path:
                    old.unlink()
            print(f"Iter {it}: Saved adapter weights to {adapter_path / name}.", flush=True)
            log({"iteration": it, "checkpoint": name, "sha256": digest})
        if args.stop_after is not None and it >= args.stop_after:
            print(f"Interrotto dopo l'iterazione {it} (--stop-after).")
            return 3

    final = adapter_path / "adapters.safetensors"
    digest = save_adapter(params, final)
    print(f"Saved final weights to {final}.")
    summary = {
        **identity,
        "iters": iters,
        "updates": optimizer.updates,
        "trained_tokens": trained_tokens,
        "wall_seconds": time.time() - started,
        "versions": library_versions(),
        "device": args.device,
        "checkpoints": {
            p.name: sha256_file(p) for p in sorted(adapter_path.glob("*_adapters.safetensors"))
        },
        "final_sha256": digest,
    }
    (run_dir / "backend-run.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
