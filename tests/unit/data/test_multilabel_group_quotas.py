"""Software-contract regressions on synthetic group IDs, not corpus or scientific gold."""

from collections import Counter
from itertools import product

import pytest

from ntruth.data.splits import group_stratified_multilabel_split as split


@pytest.mark.parametrize("sparse", [True, False])
def test_holdouts_exist_without_shared_labels(sparse: bool) -> None:
    groups = {f"group-{i}": ([f"label-{i}"] if sparse else []) for i in range(10)}
    assigned = split(groups, ratios=(8, 1, 1))
    assert set(assigned) == set(groups)
    assert Counter(assigned.values()) == {"train": 8, "validation": 1, "test": 1}


def test_group_and_label_order_do_not_affect_assignment() -> None:
    groups = {f"group-{i}": ["common"] * (i + 1) + [f"label-{i % 3}"] for i in range(12)}
    weighted = {
        g: {**Counter(reversed(labels)), "absent": 0} for g, labels in reversed(groups.items())
    }
    assert split(groups, seed="fixed", ratios=(2, 1, 1)) == split(
        weighted, seed="fixed", ratios=(2, 1, 1)
    )


def test_balances_repeated_labels_when_an_exact_group_allocation_exists() -> None:
    groups = {f"group-{i}": ["common", f"label-{i % 2}"] for i in range(12)}
    assigned = split(groups, ratios=(1, 1, 1))
    for name in ("train", "validation", "test"):
        labels = Counter(
            label for group, values in groups.items() if assigned[group] == name for label in values
        )
        assert labels == {"common": 4, "label-0": 2, "label-1": 2}


def test_sparse_small_corpora_and_disabled_partitions() -> None:
    names = ("train", "validation", "test")
    for ratios in product(range(3), repeat=3):
        enabled = {name for name, weight in zip(names, ratios, strict=True) if weight}
        if not enabled:
            continue
        assert split({}, ratios=ratios) == {}
        for n in range(1, 11):
            groups = {f"g-{i}": [] for i in range(n)}
            if n < len(enabled):
                with pytest.raises(ValueError, match="Not enough independent groups"):
                    split(groups, ratios=ratios)
                continue
            assigned = split(groups, ratios=ratios)
            assert set(assigned) == set(groups)
            assert set(assigned.values()) == enabled


@pytest.mark.parametrize("ratios", [(0, 0, 0), (1, -1, 1), (1, 1), (True, 1, 1), (1.5, 1, 1)])
def test_invalid_ratios_rejected_even_for_empty_input(ratios: tuple[int, int, int]) -> None:
    with pytest.raises(ValueError, match="Ratios"):
        split({}, ratios=ratios)


@pytest.mark.parametrize("labels", [{"x": -1}, {"x": 1.5}, {"x": True}, "single"])
def test_invalid_label_representation_is_not_silently_counted(labels: dict[str, int] | str) -> None:
    with pytest.raises(ValueError, match=r"counts|sequence"):
        split({"group": labels}, ratios=(1, 0, 0))
