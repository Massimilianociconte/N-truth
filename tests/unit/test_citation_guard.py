"""Guardrail delle citazioni del modello AI.

Il testo e sintetico (scritto per questi test) ma riproduce le trappole trovate
nei paper reali usati per la validazione locale: sillabazione delle colonne PDF,
frasi ripetute, disegni di altri studi citati in Discussione, numeri in lettere
("Thirty-five pregnant dams") e valori non presenti nella frase citata.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from ntruth.mvt_a.stage_schema import StageCompletionStatus
from ntruth.parser_ai.citation_guard import (
    CitationPolicy,
    MatchTier,
    QuoteFailure,
    QuoteLocation,
    RejectionReason,
    guard_candidate_output,
    locate_quote,
    numbers_in,
    run_guarded_parser_adapter,
)
from ntruth.parser_ai.contract import (
    ParserAIDocumentInput,
    ParserAIInput,
    ParserAISectionInput,
    validate_candidate_contract_pair,
)

INTRO = "Introduction. Earlier work fed CD-1 dams 10 mg/kg of compound X every day [12].\n"
METHODS = (
    "Methods. Thirty-five pregnant dams were assigned randomly to three groups: vehicle dams "
    "(n = 10), low-dose dams (n = 10) and high-dose dams (n = 15). Each dam received the "
    "vehicle or the compound orally by pipette once a day, from ges- tational day 0 to "
    "weaning. Brains (n = 4/group) were cut in four series and three sections per nucleus "
    "were imaged. Brains (n = 4/group) were cut in four series and three sections per nucleus "
    "were imaged.\n"
)
DISCUSSION = "Discussion. In an earlier study twelve dams per group received compound X [7].\n"
TEXT = INTRO + METHODS + DISCUSSION


def _request() -> ParserAIInput:
    methods_start = len(INTRO)
    discussion_start = len(INTRO) + len(METHODS)
    sections = (
        ParserAISectionInput(
            section_id="s-intro", role="introduction", title="Introduction", start=0,
            end=methods_start, text=INTRO,
        ),
        ParserAISectionInput(
            section_id="s-methods", role="methods", title="Methods", start=methods_start,
            end=discussion_start, text=METHODS,
        ),
        ParserAISectionInput(
            section_id="s-discussion", role="discussion", title="Discussion",
            start=discussion_start, end=len(TEXT), text=DISCUSSION,
        ),
    )  # fmt: skip
    return ParserAIInput(
        documents=(
            ParserAIDocumentInput(
                file_id="paper", filename="paper.txt", sha256="0" * 64, text=TEXT, sections=sections
            ),
        )
    )


ALLOCATION = "Thirty-five pregnant dams were assigned randomly to three groups"
GROUPS = "vehicle dams (n = 10), low-dose dams (n = 10) and high-dose dams (n = 15)"
DOSING = "Each dam received the vehicle or the compound orally by pipette once a day"
IMAGING = "to weaning. Brains (n = 4/group) were cut in four series and three sections per nucleus"


def _span(evidence_id: str, quote: str, **extra: Any) -> dict[str, Any]:
    # Offset volutamente sbagliati: il modello non sa contare i caratteri.
    return {
        "evidence_id": evidence_id,
        "file_id": "paper",
        "evidence_type": "AUTHOR_ASSERTION",
        "text": quote,
        "confidence": 0.8,
        "start": 3,
        "end": 9,
        **extra,
    }


def _payload() -> dict[str, Any]:
    return {
        "contract_version": "8.0.0",
        "experiment_blocks": [
            {
                "block_id": "b1",
                "title": "Dosing study",
                "evidence_ids": ["ev-alloc"],
                "confidence": 0.9,
            }
        ],
        "block_boundaries": [
            {
                "block_id": "b1",
                "boundary_predicates": [
                    {
                        "criterion": "DISTINCT_EXPERIMENT_SOURCE_DOCUMENT",
                        "internal_query_representability": "NOT_REPRESENTABLE",
                    }
                ],
                "rationale": "Single experiment in the document.",
                "evidence_ids": ["ev-alloc"],
                "confidence": 0.9,
            }
        ],
        "evidence_spans": [
            _span("ev-alloc", ALLOCATION),
            _span("ev-groups", GROUPS),
            _span("ev-dosing", DOSING),
            _span("ev-imaging", IMAGING),
        ],
        "candidate_nodes": [
            {
                "node_id": "n-dam",
                "block_id": "b1",
                "node_type": {"value": "Dam"},
                "label": "pregnant dams",
                "evidence_ids": ["ev-alloc"],
                "confidence": 0.9,
            }
        ],
        "factors": [
            {
                "factor_id": "f1",
                "block_id": "b1",
                "name": "compound",
                "levels": ["vehicle", "compound"],
                "allocation_level": {"value": "Dam"},
                "application_level": {"value": "Dam"},
                "evidence_ids": ["ev-dosing", "ev-alloc"],
                "confidence": 0.8,
            }
        ],
        "endpoints": [
            {
                "endpoint_id": "e1",
                "block_id": "b1",
                "name": "sections imaged",
                "evidence_ids": ["ev-imaging"],
                "confidence": 0.5,
            }
        ],
        "candidate_counts": [
            {
                "count_id": "c-total",
                "block_id": "b1",
                "kind": "reported_count_candidate",
                "candidate_value": 35,
                "raw_text": "Thirty-five pregnant dams",
                "evidence_ids": ["ev-alloc"],
                "confidence": 0.9,
            },
            {
                "count_id": "c-high",
                "block_id": "b1",
                "kind": "reported_count_candidate",
                "candidate_value": 15,
                "raw_text": "n = 15",
                "evidence_ids": ["ev-groups"],
                "confidence": 0.9,
            },
        ],
        "coverage": {
            "status": "COMPLETE",
            "covered_artifact_ids": ["paper"],
            "missing_artifact_ids": [],
            "rationale": "Synthetic methods text.",
        },
        "model_metadata": {
            "adapter_name": "fixture",
            "model_name": "fixture-model",
            "model_version": "1",
            "prompt_template_version": "candidate-v8",
        },
    }


# ------------------------------------------------------------ localizzazione


def test_quote_is_located_regardless_of_wrong_model_offsets() -> None:
    result = guard_candidate_output(_request(), _payload())
    assert result.passed_without_rejections, result.rejections
    assert result.output is not None
    # L'output ricostruito supera il controllo esatto del contratto v8.
    validate_candidate_contract_pair(_request(), result.output)
    alloc = next(span for span in result.output.evidence_spans if span.evidence_id == "ev-alloc")
    assert TEXT[alloc.start : alloc.end] == ALLOCATION
    assert {anchor.section_role for anchor in result.anchors} == {"methods"}


def test_pdf_hyphenation_is_tolerated_but_paraphrase_is_not() -> None:
    located = locate_quote(TEXT, "orally by pipette once a day, from gestational day 0 to weaning")
    assert isinstance(located, QuoteLocation)
    assert located.tier is MatchTier.HYPHEN_INSENSITIVE
    assert "ges- tational" in TEXT[located.start : located.end]
    paraphrase = locate_quote(TEXT, "dams were randomly allocated into three treatment groups")
    assert isinstance(paraphrase, QuoteFailure)
    assert paraphrase.reason is RejectionReason.QUOTE_NOT_FOUND


@pytest.mark.parametrize(
    ("quote", "reason"),
    [
        ("n = 10", RejectionReason.QUOTE_TOO_SHORT),
        ("Thirty-five pregnant dams ... three groups", RejectionReason.QUOTE_NOT_CONTIGUOUS),
        ("", RejectionReason.EMPTY_QUOTE),
        (
            "Brains (n = 4/group) were cut in four series and three sections per nucleus",
            RejectionReason.QUOTE_AMBIGUOUS,
        ),
    ],
)
def test_unusable_quotes_are_rejected(quote: str, reason: RejectionReason) -> None:
    located = locate_quote(TEXT, quote)
    assert isinstance(located, QuoteFailure)
    assert located.reason is reason


def test_position_hint_resolves_a_repeated_sentence_only_when_close() -> None:
    quote = "Brains (n = 4/group) were cut in four series and three sections per nucleus"
    second = TEXT.index(quote, TEXT.index(quote) + 1)
    near = locate_quote(TEXT, quote, start_hint=second + 5)
    assert isinstance(near, QuoteLocation) and near.start == second
    far = locate_quote(TEXT, quote, start_hint=second + 5000, policy=CitationPolicy())
    assert isinstance(far, QuoteFailure) and far.reason is RejectionReason.QUOTE_AMBIGUOUS


# --------------------------------------------------------- supporto dei valori


def test_citation_laundering_is_rejected() -> None:
    payload = _payload()
    # Frase vera, valore inventato: 12 per gruppo non compare nella frase citata.
    payload["candidate_counts"][1]["candidate_value"] = 12
    payload["candidate_counts"][1]["raw_text"] = "n = 10"
    result = guard_candidate_output(_request(), payload)
    reasons = {(item.item_id, item.reason) for item in result.rejections}
    assert ("c-high", RejectionReason.VALUE_NOT_IN_QUOTE) in reasons
    assert result.output is not None
    assert [count.count_id for count in result.output.candidate_counts] == ["c-total"]


def test_number_words_support_numeric_counts() -> None:
    result = guard_candidate_output(_request(), _payload())
    assert result.output is not None
    total = next(item for item in result.output.candidate_counts if item.count_id == "c-total")
    assert total.candidate_value == 35


def test_factor_levels_and_units_must_be_in_the_cited_sentences() -> None:
    payload = _payload()
    payload["factors"][0]["levels"] = ["vehicle", "placebo"]
    result = guard_candidate_output(_request(), payload)
    assert any(item.reason is RejectionReason.LEVEL_NOT_IN_QUOTE for item in result.rejections)

    payload = _payload()
    payload["factors"][0]["application_level"] = {"value": "Cage"}
    result = guard_candidate_output(_request(), payload)
    assert any(
        item.item_id == "f1" and item.reason is RejectionReason.UNIT_NOT_IN_QUOTE
        for item in result.rejections
    )


def test_one_letter_levels_do_not_match_inside_words() -> None:
    payload = _payload()
    payload["factors"][0]["levels"] = ["B", "vehicle"]
    result = guard_candidate_output(_request(), payload)
    assert any(item.reason is RejectionReason.LEVEL_NOT_IN_QUOTE for item in result.rejections)


def test_design_of_another_study_in_discussion_is_rejected() -> None:
    payload = _payload()
    payload["evidence_spans"].append(
        _span("ev-other", "In an earlier study twelve dams per group received compound X")
    )
    payload["candidate_counts"].append(
        {
            "count_id": "c-other", "block_id": "b1", "kind": "reported_count_candidate",
            "candidate_value": 12, "raw_text": "twelve dams per group",
            "evidence_ids": ["ev-other"], "confidence": 0.7,
        }
    )  # fmt: skip
    result = guard_candidate_output(_request(), payload)
    reasons = {(item.item_id, item.reason) for item in result.rejections}
    assert ("ev-other", RejectionReason.OUTSIDE_STUDY_SECTIONS) in reasons
    assert ("c-other", RejectionReason.UNANCHORED_EVIDENCE) in reasons


# ------------------------------------------------------ cascata e copertura


def test_rejections_cascade_and_downgrade_coverage() -> None:
    payload = _payload()
    payload["factors"][0]["levels"] = ["vehicle", "placebo"]
    payload["contrasts"] = [
        {
            "contrast_id": "k1",
            "block_id": "b1",
            "factor_ids": ["f1"],
            "compared_levels": ["vehicle", "compound"],
            "endpoint_ids": ["e1"],
            "evidence_ids": ["ev-dosing"],
            "confidence": 0.6,
        }
    ]
    result = guard_candidate_output(_request(), payload)
    reasons = {(item.item_id, item.reason) for item in result.rejections}
    assert ("k1", RejectionReason.DEPENDS_ON_REJECTED) in reasons
    assert result.output is not None
    assert result.output.coverage.status is StageCompletionStatus.FAILED
    assert result.output.coverage.missing_artifact_ids == ("paper",)


def test_guarded_adapter_runs_the_v8_structural_verification() -> None:
    raw = _payload()

    def backend(_request: ParserAIInput) -> dict[str, Any]:
        return copy.deepcopy(raw)

    stage, guarded = run_guarded_parser_adapter(backend, _request())
    assert guarded.passed_without_rejections
    assert stage.status is StageCompletionStatus.COMPLETE
    assert stage.candidates is not None
    assert len(stage.candidates.candidate_counts) == 2


def test_guarded_adapter_fails_closed_when_nothing_survives() -> None:
    raw = _payload()
    for span in raw["evidence_spans"]:
        span["text"] = "a sentence the model invented that is not in the paper"

    stage, guarded = run_guarded_parser_adapter(lambda _request: raw, _request())
    assert guarded.accepted_candidates == 0
    assert stage.status is StageCompletionStatus.FAILED


# -------------------------------------------------------------------- numeri


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Thirty-five pregnant dams", {35.0}),
        ("thirty five dams", {35.0}),
        ("brains (5±1/group)", {5.0, 1.0}),
        ("n = 10; 1,000 cells", {10.0, 1000.0, 1.0}),
        ("tre topi per gabbia", {3.0}),
    ],
)
def test_numbers_in_reads_digits_and_number_words(text: str, expected: set[float]) -> None:
    assert expected <= numbers_in(text)


def test_due_to_is_not_the_number_two() -> None:
    assert 2.0 not in numbers_in("differences due to litter size")


def test_cited_sentences_are_rejected_when_sections_are_unreliable() -> None:
    # PDF a due colonne: tutto il documento finisce in un'unica sezione "methods".
    request = ParserAIInput(
        documents=(
            ParserAIDocumentInput(
                file_id="paper",
                filename="paper.pdf",
                sha256="0" * 64,
                text=TEXT,
                sections=(
                    ParserAISectionInput(
                        section_id="all",
                        role="methods",
                        title="",
                        start=0,
                        end=len(TEXT),
                        text=TEXT,
                    ),
                ),
            ),
        )
    )
    payload = _payload()
    payload["evidence_spans"].append(
        _span("ev-other", "Earlier work fed CD-1 dams 10 mg/kg of compound X every day [12]")
    )
    payload["candidate_counts"].append(
        {
            "count_id": "c-other",
            "block_id": "b1",
            "kind": "reported_count_candidate",
            "candidate_value": 10,
            "raw_text": "10 mg/kg",
            "evidence_ids": ["ev-other"],
            "confidence": 0.7,
        }
    )
    result = guard_candidate_output(request, payload)
    reasons = {(item.item_id, item.reason) for item in result.rejections}
    assert ("ev-other", RejectionReason.CITES_OTHER_WORK) in reasons
    assert ("c-other", RejectionReason.UNANCHORED_EVIDENCE) in reasons
    # Le frasi dei Metodi senza rimandi restano accettate, con l'avviso.
    assert any("section_segmentation_unreliable" in anchor.warnings for anchor in result.anchors)
