"""Precisione dell'estrattore sui controlli negativi (revisione 2026-09-26).

Ogni caso e una formulazione comune che, prima della correzione, generava un
fatto inventato: livelli di un fattore che nessuno ha allocato ("given food or
water ad libitum"), una gabbia condivisa da animali stabulati singolarmente, un
blocco per giorno ignorato benche l'analisi fosse appaiata per giorno. Un fatto
inventato qui diventa un falso allarme a valle.
"""

from __future__ import annotations

import pytest

from ntruth.extract.facts import ExtractionResult, make_evidence
from ntruth.extract.sentences import sentence_spans
from ntruth.extract.text_extract import (
    INDIVIDUAL_HOUSING,
    _blocking_terms,
    _intervention_alternative,
    _level_names,
    _model_accounts_for,
    _SentenceIndex,
)
from ntruth.schemas.graph import NodeType


@pytest.mark.parametrize(
    "sentence",
    [
        "Mice were given food or water ad libitum.",
        "All animals received food and water ad lib or on request.",
        "Animals received training or habituation for three days.",
        "Rats were given chow or water freely.",
    ],
)
def test_routine_alternatives_are_not_factor_levels(sentence: str) -> None:
    assert _intervention_alternative(sentence) is None


@pytest.mark.parametrize(
    ("sentence", "levels"),
    [
        ("Mice received either drug or vehicle.", ["drug", "vehicle"]),
        ("Rats were fed a high-fat or control diet.", ["high-fat", "control"]),
        ("Pups were injected with saline or LPS.", ["saline", "LPS"]),
    ],
)
def test_interventions_are_still_recognised(sentence: str, levels: list[str]) -> None:
    match = _intervention_alternative(sentence)
    assert match is not None
    assert _level_names(match) == levels


@pytest.mark.parametrize(
    "sentence",
    [
        "Mice were housed individually.",
        "Twenty singly housed rats were used.",
        "Animals were single-housed after surgery.",
        "I topi sono stati stabulati singolarmente.",
    ],
)
def test_individual_housing_is_recognised(sentence: str) -> None:
    assert INDIVIDUAL_HOUSING.search(sentence)


def test_group_housing_is_not_individual_housing() -> None:
    assert not INDIVIDUAL_HOUSING.search("Mice were housed four per cage.")


@pytest.mark.parametrize(
    "text",
    [
        "Data were compared with a paired t-test with day as the pairing factor.",
        "Viability was analysed with a paired t-test, paired by day.",
        "Experimental day was included as a blocking factor in a two-way ANOVA.",
    ],
)
def test_analysis_blocking_by_day_is_a_model_term(text: str) -> None:
    assert _blocking_terms(text) == (NodeType.BATCH,)


@pytest.mark.parametrize(
    "text",
    [
        "Randomisation was stratified by day and data were analysed with a t-test.",
        "Wells were blocked by day and compared with an unpaired t-test.",
        "The drug was given at 10 mg/kg per day and compared with a t-test.",
        "A paired t-test was not stratified; no pairing by day was used.",
    ],
)
def test_design_blocking_is_not_an_analysis_term(text: str) -> None:
    assert _blocking_terms(text) == ()


def test_random_effect_for_day_is_recognised_as_batch() -> None:
    assert _model_accounts_for("LMM: y ~ drug + (1|day)") == (NodeType.BATCH,)
    assert _model_accounts_for("a random intercept for experimental day") == (NodeType.BATCH,)


def _linear_scan(text: str, position: int) -> str:
    """Comportamento precedente: prima frase che contiene la posizione."""
    for start, end in sentence_spans(text, semicolon=True):
        if start <= position < end:
            return text[start:end]
    return text


@pytest.mark.parametrize(
    "text",
    [
        "Cells were plated. Three wells per plate; n = 3 cultures! Data were pooled",
        "..n = 3?? mice; ;",
        "No punctuation at all here",
    ],
)
def test_sentence_index_matches_a_linear_scan_on_normal_text(text: str) -> None:
    index = _SentenceIndex(text)
    for position in range(len(text)):
        assert index.around(position) == _linear_scan(text, position), position


def test_sentence_context_is_bounded_on_unpunctuated_text() -> None:
    text = " ".join(f"{value} cells" for value in range(4000))
    index = _SentenceIndex(text)
    position = text.index("2000 cells")
    context = index.around(position)
    assert "2000 cells" in context
    assert len(context) <= 1000


def _span(start: int) -> object:
    return make_evidence(
        file_id="f",
        section_id="s",
        section_title="Methods",
        start=start,
        end=start + 5,
        text=f"span{start}",
        parser_version="test",
    )


def test_evidence_registration_survives_external_list_changes() -> None:
    result = ExtractionResult()
    first, second = _span(0), _span(10)
    result.register(first)  # type: ignore[arg-type]
    result.register(first)  # type: ignore[arg-type]
    assert len(result.evidence) == 1
    # Estensione esterna (merge, coreference): l'indice deve ricostruirsi.
    result.evidence.extend([second])  # type: ignore[list-item]
    result.register(second)  # type: ignore[arg-type]
    assert len(result.evidence) == 2
    # Sostituzione della lista (dedupe): nessun ID dimenticato o duplicato.
    result.evidence = [first]  # type: ignore[list-item]
    result.register(second)  # type: ignore[arg-type]
    result.register(first)  # type: ignore[arg-type]
    assert [span.id for span in result.evidence] == [first.id, second.id]  # type: ignore[attr-defined]
