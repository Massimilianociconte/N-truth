"""Il backend PyTorch della lane Colab replica mlx-lm (parti senza torch)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "models" / "local" / "minicpm5-2b-bf16"


def _backend() -> Any:
    spec = importlib.util.spec_from_file_location(
        "train_lora_torch", ROOT / "training" / "colab" / "train_lora_torch.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# PyYAML non è negli extra dev/api installati dalla CI: senza, il modulo si salta.
pytest.importorskip("yaml")
tl = _backend()
CONFIG = tl.load_config(ROOT / "training" / "configs" / "mlx" / "fast-extract-lora-bf16.yaml")


def test_learning_rate_matches_mlx_schedule() -> None:
    mx = pytest.importorskip("mlx.core")
    from mlx_lm.tuner.utils import build_schedule

    schedule = build_schedule(CONFIG["lr_schedule"])
    for update in (0, 1, 24, 47, 48, 49, 50, 800, 1599, 1648, 1700):
        assert tl.learning_rate_at(update, CONFIG) == pytest.approx(
            float(schedule(mx.array(update))), rel=1e-6, abs=1e-12
        )


class _ToyDataset:
    """Record grezzi con ``process`` come ``ChatDataset`` (token e inizio della risposta)."""

    def __init__(self, sizes: list[int]) -> None:
        self._data: list[dict[str, Any]] = [
            {"messages": [], "size": n} if n % 5 == 0 else {"messages": []} for n in sizes
        ]
        self._sizes = sizes

    def process(self, record: dict[str, Any]) -> tuple[list[int], int]:
        index = self._data.index(record)
        n = self._sizes[index]
        return list(range(1, n + 1)), n // 3

    def __getitem__(self, idx: int) -> dict[str, Any]:
        return self._data[idx]

    def __len__(self) -> int:
        return len(self._data)


def test_batches_and_evaluations_match_mlx_trainer() -> None:
    pytest.importorskip("mlx.core")
    from mlx_lm.tuner.datasets import CacheDataset
    from mlx_lm.tuner.trainer import iterate_batches

    rng = np.random.default_rng(7)
    train_sizes = [int(n) for n in rng.integers(20, 120, 41)]
    val_sizes = [int(n) for n in rng.integers(20, 120, 13)]
    train, val = _ToyDataset(train_sizes), _ToyDataset(val_sizes)
    config = {
        **CONFIG,
        "batch_size": 2,
        "iters": 50,
        "steps_per_eval": 7,
        "val_batches": 3,
        "max_seq_length": 100,
        "seed": 13,
    }
    train_items = [train.process(train[i]) for i in range(len(train))]
    val_items = [val.process(val[i]) for i in range(len(val))]
    train_b = tl.make_batches(train._data, 2)
    val_b = tl.make_batches(val._data, 2)
    plan = tl.batch_plan(len(train_b), len(val_b), config)

    np.random.seed(13)
    cached_train, cached_val = CacheDataset(train), CacheDataset(val)
    generator = iterate_batches(cached_train, 2, 100, loop=True)
    for it, (batch, bounds) in zip(range(1, 51), generator, strict=False):
        planned = next(plan)
        ours, our_bounds = tl.collate([train_items[j] for j in train_b[planned.train_batch]], 100)
        assert np.array_equal(np.array(batch), ours)
        assert np.array_equal(np.array(bounds), our_bounds)
        if it == 1 or it % 7 == 0 or it == 50:
            val_gen = iterate_batches(cached_val, 2, 100)
            expected = [np.array(b) for _, (b, _) in zip(range(3), val_gen, strict=False)]
            assert planned.val_batches is not None
            got = [
                tl.collate([val_items[j] for j in val_b[i]], 100)[0] for i in planned.val_batches
            ]
            assert all(np.array_equal(a, b) for a, b in zip(expected, got, strict=True))
        else:
            assert planned.val_batches is None


def test_batches_follow_record_length_not_token_count() -> None:
    records = [{"messages": []}, {"messages": [], "extra": 1}, {"messages": []}, {"messages": []}]
    assert tl.make_batches(records, 2) == [[0, 2], [3, 1]]


def test_collate_pads_like_mlx_and_truncates() -> None:
    batch, bounds = tl.collate([([5] * 40, 10), ([6] * 70, 20)], max_seq_length=64)
    assert batch.shape == (2, 64)
    assert bounds.tolist() == [[10, 40], [20, 64]]
    batch, _ = tl.collate([([5] * 40, 10), ([6] * 33, 20)], max_seq_length=2048)
    assert batch.shape == (2, 65)


@pytest.mark.skipif(not (MODEL / "tokenizer.json").is_file(), reason="tokenizer locale assente")
def test_tokenization_matches_mlx_chat_dataset() -> None:
    pytest.importorskip("mlx.core")
    import argparse

    from mlx_lm.tokenizer_utils import load as load_tokenizer
    from mlx_lm.tuner.datasets import create_dataset
    from transformers import AutoTokenizer

    records = [
        {
            "messages": [
                {"role": "system", "content": "Copy exactly."},
                {"role": "user", "content": "<passage>\n20 mice per cage\n</passage>\n\nTask"},
                {"role": "assistant", "content": '[["20 mice", "Animal"]]'},
            ]
        }
    ]
    tokenizer = load_tokenizer(MODEL)
    mlx_dataset = create_dataset(records, tokenizer, argparse.Namespace(**CONFIG))  # type: ignore[arg-type]
    hf = AutoTokenizer.from_pretrained(str(MODEL))
    ours = tl.tokenize_record(hf, records[0], True, tl.mlx_enable_thinking(hf))
    expected = mlx_dataset.process(records[0])
    assert ours == (list(expected[0]), expected[1])
