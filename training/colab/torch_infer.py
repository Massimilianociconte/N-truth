#!/usr/bin/env python3
"""Generazione PyTorch (CUDA) per la selezione dei checkpoint su Colab.

``eval_fast_extract.py --backend torch`` usa questo modulo al posto di mlx-lm; il
resto della valutazione (file, punteggi, vincoli, selezione) e lo stesso codice.
Replica di ``mlx_lm.load`` + ``batch_generate``:

- modello base in bf16 da transformers; adapter nel formato mlx-lm caricato sugli
  stessi moduli del training (``train_lora_torch.attach_lora``): ramo LoRA in
  float32, dropout spento;
- prompt dal chat template come ``TokenizerWrapper`` (ids, nessun dizionario);
- token di stop: ``eos_token_id`` del ``config.json`` del modello, come mlx-lm
  quando li passa a ``TokenizerWrapper`` (per MiniCPM5 sono due);
- decodifica greedy fino a ``max_tokens`` token; il testo esclude il token di stop.

Differenze dichiarate, solo numeriche: kernel CUDA e padding a sinistra nei batch.
Il notebook di selezione le misura contro le predizioni MLX di ``e20-base`` prima
di usare la selezione su Colab.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

BACKEND_VERSION = "ntruth-torch-infer/1.0.0"


def eos_token_ids(model_dir: Path, tokenizer: Any) -> list[int]:
    """Come ``mlx_lm.utils.load``: ``eos_token_id`` del config, altrimenti del tokenizer."""

    config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    value = config.get("eos_token_id")
    if value is None:
        value = tokenizer.eos_token_id
    return sorted({int(v) for v in (value if isinstance(value, list) else [value])})


def until_stop(tokens: Sequence[int], stop: set[int]) -> list[int]:
    """I token generati prima del primo token di stop (escluso, come mlx-lm)."""

    out: list[int] = []
    for token in tokens:
        if token in stop:
            break
        out.append(int(token))
    return out


def length_order(prompts: Sequence[Sequence[int]]) -> list[int]:
    """Indici dal prompt piu lungo al piu corto: batch con meno padding, ordine stabile."""

    return sorted(range(len(prompts)), key=lambda i: (-len(prompts[i]), i))


class TorchTokenizer:
    """Le parti di ``TokenizerWrapper`` che usa ``eval_fast_extract.py``."""

    def __init__(self, tokenizer: Any, eos: Sequence[int]) -> None:
        self._tokenizer = tokenizer
        self.eos_token_ids = list(eos)

    def apply_chat_template(self, messages: Any, **kwargs: Any) -> list[int]:
        ids = self._tokenizer.apply_chat_template(
            messages, tokenize=True, return_dict=False, **kwargs
        )
        return [int(t) for t in ids]

    def encode(self, text: str) -> list[int]:
        return [int(t) for t in self._tokenizer.encode(text)]

    def decode(self, tokens: Sequence[int]) -> str:
        return str(self._tokenizer.decode(list(tokens)))

    @property
    def pad_token_id(self) -> int:
        pad = self._tokenizer.pad_token_id
        return int(pad if pad is not None else self.eos_token_ids[0])


class TorchModel:
    """Modello con adapter, pronto per la generazione greedy a batch."""

    backend = "torch"

    def __init__(self, model: Any, device: str) -> None:
        self.model = model
        self.device = device


def load(
    model_dir: str,
    adapter_path: str | None = None,
    device: str | None = None,
    dtype: str = "bfloat16",
) -> tuple[TorchModel, TorchTokenizer]:
    """Modello e tokenizer; ``dtype`` diverso da bf16 solo per i controlli di equivalenza."""

    import torch  # type: ignore[import-not-found]
    from safetensors.torch import load_file
    from train_lora_torch import attach_lora
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    root = Path(model_dir)
    hf_tokenizer = AutoTokenizer.from_pretrained(str(root))
    tokenizer = TorchTokenizer(hf_tokenizer, eos_token_ids(root, hf_tokenizer))
    model: Any = AutoModelForCausalLM.from_pretrained(
        str(root), dtype=getattr(torch, dtype), attn_implementation="sdpa"
    )
    model = model.to(device)
    model.requires_grad_(False)
    if adapter_path is not None:
        adapter = Path(adapter_path)
        config = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
        params = attach_lora(model, config, torch.Generator().manual_seed(0))
        weights = load_file(str(adapter / "adapters.safetensors"))
        if set(weights) != set(params):
            missing, extra = set(params) - set(weights), set(weights) - set(params)
            raise SystemExit(
                f"adapter diverso dai moduli LoRA: mancano {sorted(missing)[:3]}, "
                f"in piu {sorted(extra)[:3]}"
            )
        with torch.no_grad():
            for name, param in params.items():
                param.copy_(weights[name].to(param.device, dtype=param.dtype))
                param.requires_grad_(False)
    model.eval()
    return TorchModel(model, device), tokenizer


def generate(
    model: TorchModel,
    tokenizer: TorchTokenizer,
    prompts: Sequence[Sequence[int]],
    max_tokens: int,
    batch: int,
) -> list[str]:
    """Testi generati in greedy, nell'ordine dei prompt."""

    import torch

    stop = set(tokenizer.eos_token_ids)
    pad = tokenizer.pad_token_id
    texts: list[str] = [""] * len(prompts)
    order = length_order(prompts)
    for offset in range(0, len(order), batch):
        chunk = order[offset : offset + batch]
        width = max(len(prompts[i]) for i in chunk)
        ids = torch.full((len(chunk), width), pad, dtype=torch.long)
        mask = torch.zeros((len(chunk), width), dtype=torch.long)
        for row, index in enumerate(chunk):
            prompt = list(prompts[index])
            ids[row, width - len(prompt) :] = torch.tensor(prompt, dtype=torch.long)
            mask[row, width - len(prompt) :] = 1
        with torch.no_grad():
            output = model.model.generate(
                input_ids=ids.to(model.device),
                attention_mask=mask.to(model.device),
                max_new_tokens=max_tokens,
                do_sample=False,
                temperature=None,
                top_p=None,
                top_k=None,
                eos_token_id=sorted(stop),
                pad_token_id=pad,
            )
        for row, index in enumerate(chunk):
            generated = output[row, width:].tolist()
            texts[index] = tokenizer.decode(until_stop(generated, stop))
    return texts
