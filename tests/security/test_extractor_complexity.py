"""Complessita dell'estrattore su testo ostile o degenere (PRD NFR-13).

Prima della revisione 2026-09-26 due costrutti rendevano l'analisi di un singolo
documento quadratica o peggiore: un paragrafo di soli numeri da 80k caratteri
(dati incollati) richiedeva oltre un minuto, e 800 spazi tra due parole (testo
allineato in colonne) bastavano a bloccare una regex di relazione per un minuto.
I budget sono larghi di ordini di grandezza rispetto al tempo attuale: il test
intercetta il ritorno del comportamento superlineare, non misura prestazioni.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from conftest import analyze_directory

from ntruth.extract.text_extract import (
    DERIVED_RELATION,
    PER_RELATION,
    PLATED_RELATION,
    POOL_RELATION,
    REPEATED_MEASURE,
)

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "pattern",
    [PER_RELATION, PLATED_RELATION, DERIVED_RELATION, POOL_RELATION, REPEATED_MEASURE],
    ids=["per", "plated", "derived", "pool", "repeated"],
)
@pytest.mark.parametrize("gap", [" ", "\t", "\n"], ids=["space", "tab", "newline"])
def test_relation_patterns_do_not_backtrack_on_long_whitespace(pattern, gap: str) -> None:
    text = ("cells" + gap * 2000 + "per mouse " + "a" + gap * 2000 + "b ") * 3
    started = time.perf_counter()
    pattern.findall(text)
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize(
    "unit",
    [
        "n = 3 12 1,000 ",  # dati numerici incollati senza punteggiatura
        "a" + " " * 50 + "b ",  # colonne allineate con spazi
    ],
    ids=["numbers", "aligned-columns"],
)
def test_degenerate_paragraph_is_analysed_in_linear_time(tmp_path: Path, unit: str) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "methods.md").write_text(
        "# Methods\n\n" + unit * (80_000 // len(unit)) + ".\n", encoding="utf-8"
    )
    started = time.perf_counter()
    analyze_directory(source, tmp_path / "workspace")
    assert time.perf_counter() - started < 30.0
