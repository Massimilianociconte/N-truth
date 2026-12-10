"""Group-stratified multilabel splitting, deterministic tie-breakers, and anti-leakage invariants."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

DEFAULT_SEED = "20260803"


class SplitError(RuntimeError):
    """Split calculation or validation failure."""


def _stable_hash(seed: str, group_id: str) -> str:
    return hashlib.sha256(f"{seed}\0{group_id}".encode()).hexdigest()


def stable_split(
    group_ids: Sequence[str],
    seed: str = DEFAULT_SEED,
    ratios: tuple[int, int, int] = (80, 10, 10),
) -> dict[str, str]:
    if len(ratios) != 3 or any(x < 0 for x in ratios) or sum(ratios) <= 0:
        raise ValueError("Ratios must contain three non-negative values with positive sum")
    unique = sorted(set(str(x) for x in group_ids), key=lambda x: (_stable_hash(seed, x), x))
    n = len(unique)
    total = sum(ratios)
    exact = [n * ratio / total for ratio in ratios]
    counts = [int(val) for val in exact]
    remainder = n - sum(counts)
    order = sorted(range(3), key=lambda idx: (-(exact[idx] - counts[idx]), idx))
    for idx in order[:remainder]:
        counts[idx] += 1
    n_train, n_val, _n_test = counts
    mapping: dict[str, str] = {}
    for idx, group_id in enumerate(unique):
        if idx < n_train:
            split = "train"
        elif idx < n_train + n_val:
            split = "validation"
        else:
            split = "test"
        mapping[group_id] = split
    return mapping


def _group_quotas(n: int, ratios: tuple[int, int, int]) -> list[int]:
    """Integer group counts nearest the requested mix, with one per enabled partition."""
    if len(ratios) != 3 or any(type(r) is not int or r < 0 for r in ratios) or not any(ratios):
        raise ValueError("Ratios must contain three non-negative integers with positive sum")
    active = [i for i, ratio in enumerate(ratios) if ratio]
    if n == 0:
        return [0, 0, 0]
    if n < len(active):
        raise ValueError("Not enough independent groups for the requested non-zero split ratios")

    # Largest remainders with a lower bound of one for each enabled split. Use
    # integer numerators so all ties are exact, even for large weights.
    total = sum(ratios)
    targets = [n * r for r in ratios]
    quotas = [max(int(r > 0), target // total) for r, target in zip(ratios, targets, strict=True)]
    while sum(quotas) > n:
        donor = max(
            (i for i in active if quotas[i] > 1), key=lambda i: (quotas[i] * total - targets[i], i)
        )
        quotas[donor] -= 1
    while sum(quotas) < n:
        recipient = max(active, key=lambda i: (targets[i] - quotas[i] * total, -i))
        quotas[recipient] += 1
    return quotas


def group_stratified_multilabel_split(
    group_labels: Mapping[str, Sequence[str] | Mapping[str, int]],
    seed: str = DEFAULT_SEED,
    ratios: tuple[int, int, int] = (80, 10, 10),
) -> dict[str, str]:
    """Split whole groups into hard group-count quotas; label balance is best effort.

    Zero-weight splits are excluded. Nonempty inputs with fewer groups than
    enabled splits are rejected rather than silently producing an empty holdout.
    Repeated labels and their count-map representation are equivalent. This
    helper assigns new splits; do not use it to reconstruct a frozen split map.
    """
    n = len(group_labels)
    quotas = _group_quotas(n, ratios)
    if not n:
        return {}

    counts_by_group: dict[str, Counter[str]] = {}
    totals: Counter[str] = Counter()
    support: Counter[str] = Counter()
    for group, labels in group_labels.items():
        if isinstance(labels, str):
            raise ValueError("Pass a sequence of labels, not a single string")
        counts = Counter(labels)
        if any(type(count) is not int or count < 0 for count in counts.values()):
            raise ValueError("Label counts must be non-negative integers")
        counts_by_group[group] = +counts  # Ignore zero-count labels in ordering and scoring.
        totals.update(counts_by_group[group])
        support.update(counts_by_group[group].keys())

    # Allocate groups carrying the rarest labels before consuming capacity
    # with unlabeled groups. Group IDs and the seed resolve ordering ties.
    def priority(group: str) -> tuple[int, str, str]:
        rarity = min((support[label] for label in counts_by_group[group]), default=n + 1)
        return rarity, _stable_hash(seed, group), group

    names = ("train", "validation", "test")
    remaining = quotas.copy()
    assigned: list[Counter[str]] = [Counter() for _ in names]

    def choose_split(counts: Counter[str]) -> int:
        # The candidate-dependent part of the reduction in global squared
        # label-count error. Targets use the feasible group fractions quotas/n.
        # All comparisons are integral and independent of label insertion order.
        def score(i: int) -> tuple[int, int, int]:
            gain = sum(
                k * (totals[label] * quotas[i] - n * assigned[i][label])
                for label, k in counts.items()
            )
            return gain, remaining[i], -i

        return max((i for i in range(len(names)) if remaining[i]), key=score)

    result: dict[str, str] = {}
    for group in sorted(group_labels, key=priority):
        counts = counts_by_group[group]
        chosen = choose_split(counts)
        result[group] = names[chosen]
        remaining[chosen] -= 1
        assigned[chosen].update(counts)
    return result


def validate_anti_leakage(split_map: Mapping[str, str]) -> None:
    train_groups = {g for g, s in split_map.items() if s == "train"}
    val_groups = {g for g, s in split_map.items() if s == "validation"}
    test_groups = {g for g, s in split_map.items() if s in {"test", "trial"}}

    if not train_groups.isdisjoint(val_groups):
        overlap = sorted(train_groups & val_groups)
        raise SplitError(f"Leakage detected between train and validation: {overlap[:5]}")
    if not train_groups.isdisjoint(test_groups):
        overlap = sorted(train_groups & test_groups)
        raise SplitError(f"Leakage detected between train and test/trial: {overlap[:5]}")
    if not val_groups.isdisjoint(test_groups):
        overlap = sorted(val_groups & test_groups)
        raise SplitError(f"Leakage detected between validation and test/trial: {overlap[:5]}")


def load_craft_2019_shared_task_split(manifest_path: Path) -> tuple[str, dict[str, str]]:
    """Loads and validates official CRAFT Shared Task 2019 partition."""
    if not manifest_path.exists():
        raise SplitError(f"CRAFT shared task manifest missing: {manifest_path}")

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    train_dev = data.get("train_dev_pmcids", [])
    test_pmc = data.get("test_pmcids", [])

    if len(train_dev) != 67:
        raise SplitError(f"CRAFT train_dev_pmcids count must be 67, found {len(train_dev)}")
    if len(test_pmc) != 30:
        raise SplitError(f"CRAFT test_pmcids count must be 30, found {len(test_pmc)}")

    s_train_dev = set(train_dev)
    s_test = set(test_pmc)

    if not s_train_dev.isdisjoint(s_test):
        raise SplitError("CRAFT train_dev and test PMCID sets are not disjoint")
    if len(s_train_dev | s_test) != 97:
        raise SplitError(f"CRAFT total PMCID count must be 97, found {len(s_train_dev | s_test)}")

    train_val_map = stable_split(train_dev, seed=DEFAULT_SEED, ratios=(90, 10, 0))
    mapping: dict[str, str] = {}
    for pmcid in train_dev:
        mapping[pmcid] = "train" if train_val_map.get(pmcid) == "train" else "validation"
    for pmcid in test_pmc:
        mapping[pmcid] = "test"

    return "craft_shared_task_2019", mapping


def preclinie_group_id(doc_id: str) -> str:
    normalized = doc_id.strip()
    match = re.search(r"(?i)(my_pdf\d+)", normalized)
    if match:
        return match.group(1).lower()
    reduced = re.sub(
        r"(?i)(?:new)?(?:_|\^|-)?(?:method|methods|title|abstract|title\^abstract|title_abstract)$",
        "",
        normalized,
    )
    return reduced.lower() or normalized.lower()


def measeval_article_id(paragraph_id: str) -> str:
    stem = Path(paragraph_id).stem
    match = re.match(r"^(.+)-\d+$", stem)
    return match.group(1) if match else stem
