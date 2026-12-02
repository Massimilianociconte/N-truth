"""Regressioni BUG 2 su safe_methods: claim di allocazione, conteggi in lettere, ref risolti.

Porta i casi dello spike (probe_safe_methods.py) con l'esito atteso dopo la
correzione, piu i casi nuovi: randomizzazione/blinding con stato UNKNOWN,
conteggi scritti in parole o cifre e risoluzione dei ref contro un record.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ntruth.reporting.safe_methods import (
    SafeMethodsFactKind,
    SafeMethodsKnowledgeState,
    SafeMethodsMode,
    SafeMethodsRecord,
    SafeMethodsRecordEntry,
    SafeMethodsRecordPhase,
    SafeMethodsSentence,
    render_safe_methods,
    validate_against_record,
    validate_no_strengthening,
)

K = SafeMethodsKnowledgeState
M = SafeMethodsMode
F = SafeMethodsFactKind


def _sentence(
    text: str,
    *,
    mode: SafeMethodsMode = M.TEMPLATE_FROM_CONFIRMED_PLAN,
    state: SafeMethodsKnowledgeState = K.PRESENT,
    refs: tuple[str, ...] = ("fact:design",),
) -> SafeMethodsSentence:
    return SafeMethodsSentence(
        sentence_id="sm-test",
        mode=mode,
        text=text,
        claim_or_evidence_refs=refs,
        knowledge_state=state,
    )


def _record(
    *entries: tuple[str, SafeMethodsKnowledgeState, SafeMethodsFactKind],
    phase: SafeMethodsRecordPhase = SafeMethodsRecordPhase.PLANNED,
) -> SafeMethodsRecord:
    return SafeMethodsRecord(
        phase=phase,
        entries=tuple(
            SafeMethodsRecordEntry(ref=ref, knowledge_state=state, kind=kind)
            for ref, state, kind in entries
        ),
    )


# Casi dello spike: (id, mode, stato, refs, testo, errore atteso o None).
SPIKE_CASES: tuple[tuple[str, M, K, tuple[str, ...], str, str | None], ...] = (
    (
        "alloc_present",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("fact:assignment_unit_type",),
        "Planned allocation level for gestational_treatment: dam (user-declared).",
        None,
    ),
    (
        "measured_on_present",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("fact:measured_on",),
        "Planned endpoint pup_body_weight_P21 is measured on individual pups nested in litters.",
        None,
    ),
    (
        "random_placeholder",
        M.UNKNOWN_PLACEHOLDER,
        K.NOT_REPORTED,
        (),
        "[NOT_REPORTED: randomisation method]",
        None,
    ),
    (
        "blinding_placeholder",
        M.UNKNOWN_PLACEHOLDER,
        K.NOT_REPORTED,
        (),
        "[NOT_REPORTED: blinding of outcome assessment]",
        None,
    ),
    (
        "random_present_with_ref",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("fact:randomisation",),
        "Dams were randomised to vehicle or drug using a computer-generated sequence.",
        None,
    ),
    # BUG 2: prima passava con stato UNKNOWN perche cercava solo "assigned".
    (
        "random_unknown_assertive",
        M.CONDITIONAL_DRAFT,
        K.UNKNOWN,
        ("fact:randomisation",),
        "Dams were randomised to vehicle or drug.",
        "assertive executed prose",
    ),
    (
        "n_without_count_ref",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("fact:planned",),
        "Planned n = 4 dams per group.",
        "n =",
    ),
    (
        "n_with_count_ref",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("count:COUNT-PLANNED-QD-vehicle",),
        "Planned n = 4 dams per group (planned_unit_count).",
        None,
    ),
    # Conteggio "4 dams" senza ref di conteggio: ora e catturato dalla regola n =.
    (
        "power_justification",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("power-plan:PP-001",),
        "Planned sample size of 4 dams per group follows user power plan PP-001.",
        "n =",
    ),
    (
        "independent_unknown",
        M.CONDITIONAL_DRAFT,
        K.UNKNOWN,
        ("fact:assignment",),
        "Dams were independently assigned to treatment if allocation is confirmed.",
        "assertive executed prose",
    ),
    (
        "bio_replicates",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("count:pups",),
        "Pups served as biological replicates.",
        "biological replicates",
    ),
    (
        "blinded_present",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("fact:blinding",),
        "Outcome assessors were blinded to group.",
        None,
    ),
    (
        "handoff_neutral",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("handoff:STRUCTURAL_CONSTRAINT",),
        "Statistical strategy is handed off to a biostatistician; no test is recommended "
        "in this draft.",
        None,
    ),
    (
        "validated_design",
        M.TEMPLATE_FROM_CONFIRMED_PLAN,
        K.PRESENT,
        ("fact:x",),
        "This is a validated design.",
        "validated design",
    ),
    (
        "executed_unknown",
        M.EXECUTED,
        K.UNKNOWN,
        ("fact:x",),
        "Litter size was standardised on P1.",
        "assertive executed prose",
    ),
)


@pytest.mark.parametrize(
    ("case_id", "mode", "state", "refs", "text", "error"),
    SPIKE_CASES,
    ids=[case[0] for case in SPIKE_CASES],
)
def test_spike_cases_have_the_corrected_outcome(
    case_id: str,
    mode: M,
    state: K,
    refs: tuple[str, ...],
    text: str,
    error: str | None,
) -> None:
    if error is None:
        sentence = _sentence(text, mode=mode, state=state, refs=refs)
        assert render_safe_methods((sentence,)) == text
        return
    with pytest.raises(ValidationError, match=error):
        _sentence(text, mode=mode, state=state, refs=refs)


@pytest.mark.parametrize(
    ("original_text", "original_mode", "original_state", "edited", "error"),
    [
        (
            "[NOT_REPORTED: randomisation method]",
            M.UNKNOWN_PLACEHOLDER,
            K.NOT_REPORTED,
            "Dams were randomised to vehicle or drug.",
            "removed hedge token: NOT_REPORTED",
        ),
        (
            "[NOT_REPORTED: blinding of outcome assessment]",
            M.UNKNOWN_PLACEHOLDER,
            K.NOT_REPORTED,
            "Outcome assessment was blinded.",
            "removed hedge token: NOT_REPORTED",
        ),
        (
            "Planned allocation level for gestational_treatment: dam (user-declared).",
            M.TEMPLATE_FROM_CONFIRMED_PLAN,
            K.PRESENT,
            "Dams were randomised at the dam level.",
            "invented randomization",
        ),
    ],
)
def test_spike_edits_stay_rejected(
    original_text: str,
    original_mode: M,
    original_state: K,
    edited: str,
    error: str,
) -> None:
    refs: tuple[str, ...] = () if original_mode is M.UNKNOWN_PLACEHOLDER else ("fact:x",)
    original = _sentence(original_text, mode=original_mode, state=original_state, refs=refs)
    with pytest.raises(ValueError, match=error):
        validate_no_strengthening(original, edited)


@pytest.mark.parametrize(
    "text",
    [
        "Dams were randomised to vehicle or drug.",
        "Randomised dams receive vehicle or drug.",
        "Animals are randomly allocated to levels.",
        "Random assignment of cages to diet levels.",
        "Outcome assessors are blinded to group.",
        "Scoring is masked to treatment.",
        "Le madri sono randomizzate ai livelli.",
        "La valutazione avviene in cieco.",
        "The study is double-blind.",
        "Assessors are blind to treatment.",
        "Assessors are unaware of the allocation.",
        "Studio in doppio cieco.",
        "Valutatori ignari del trattamento.",
        # Un placeholder altrove nella frase non rende accettabile il claim.
        "Dams were randomised. [UNKNOWN: randomisation method]",
    ],
)
def test_randomisation_and_blinding_claims_are_assertive_when_unknown(text: str) -> None:
    for state in (K.UNKNOWN, K.NOT_REPORTED):
        with pytest.raises(ValidationError, match="assertive executed prose"):
            _sentence(text, mode=M.CONDITIONAL_DRAFT, state=state, refs=("fact:allocation",))


@pytest.mark.parametrize(
    "text",
    [
        "Ten dams were mated.",
        "Planned: ten dams per group.",
        "A dozen mice per level.",
        "Twelve time-mated C57BL/6J dams.",
        "4 dams per group.",
        "Sono previste dieci madri per livello.",
        "Venti topi per gruppo.",
        # Conteggi senza sostantivo di unita.
        "Eight per group.",
        "Twelve in each arm.",
        "8 per group.",
        "A dozen per condition.",
        "Dodici per gruppo.",
        "Groups of ten.",
        "Twenty were included.",
        "In total, 20 were included.",
        "Venti sono stati inclusi.",
    ],
)
def test_counts_in_words_or_digits_need_a_count_reference(text: str) -> None:
    with pytest.raises(ValidationError, match="n ="):
        _sentence(text, refs=("fact:design",))
    with_count = _sentence(text, refs=("count:planned-dams",))
    original = _sentence("Planned allocation unit: dam.", refs=("fact:design",))
    with pytest.raises(ValueError, match="n ="):
        validate_no_strengthening(original, f"{original.text} {text}")
    assert render_safe_methods((with_count,)) == with_count.text


@pytest.mark.parametrize(
    "text",
    [
        "Records describe two preparations per donor.",
        "Records describe one preparation per source.",
        "One culture preparation per donor.",
        "Cells are seeded in 24-well plates at 37 °C for 24 h.",
        "Endpoint body_weight is recorded at P21.",
        "Allocation seed: 8231907716.",
        "Samples collected on day 7 were measured.",
        "Harvest at day 7 per group schedule.",
        "Concentration levels of 1 mM and 10 mM.",
        "Plate 2 is used for the vehicle.",
        "Version 3 was used.",
    ],
)
def test_structural_or_non_count_numbers_are_not_counts(text: str) -> None:
    sentence = _sentence(text, refs=("fact:design",))
    assert render_safe_methods((sentence,)) == text


def test_unresolved_reference_fails_against_the_record() -> None:
    record = _record(("fact:design", K.PRESENT, F.GENERIC))
    resolved = _sentence("Planned factor: treatment.", refs=("fact:design",))
    assert render_safe_methods((resolved,), record=record) == resolved.text

    dangling = _sentence("Planned factor: treatment.", refs=("fact:x",))
    with pytest.raises(ValueError, match=r"unresolved reference: fact:x"):
        render_safe_methods((dangling,), record=record)
    with pytest.raises(ValueError, match="unresolved reference"):
        validate_no_strengthening(dangling, dangling.text, record=record)


def test_present_sentence_cannot_assert_an_unknown_record_fact() -> None:
    record = _record(("fact:randomisation", K.UNKNOWN, F.RANDOMISATION))
    sentence = _sentence(
        "Dams are allocated from a computer-generated randomised list.",
        refs=("fact:randomisation",),
    )
    with pytest.raises(ValueError, match="UNKNOWN in the record"):
        validate_against_record(sentence, record)


@pytest.mark.parametrize(
    ("text", "kind", "label"),
    [
        ("Dams are randomised from a seeded list.", F.RANDOMISATION, "randomisation"),
        ("Outcome assessors are blinded to group.", F.BLINDING, "blinding"),
        ("Dams are independently assigned to levels.", F.INDEPENDENT_ASSIGNMENT, "independ"),
        ("Planned n = 4 dams per level.", F.COUNT, "count"),
    ],
)
def test_claims_require_a_present_fact_of_the_matching_kind(
    text: str, kind: SafeMethodsFactKind, label: str
) -> None:
    refs = ("fact:design", "count:planned") if kind is F.COUNT else ("fact:design",)
    generic_only = _record(
        ("fact:design", K.PRESENT, F.GENERIC),
        ("count:planned", K.PRESENT, F.GENERIC),
    )
    sentence = _sentence(text, refs=refs)
    with pytest.raises(ValueError, match=label):
        render_safe_methods((sentence,), record=generic_only)

    confirming_ref = "count:planned" if kind is F.COUNT else "fact:confirming"
    confirmed = _record(
        ("fact:design", K.PRESENT, F.GENERIC),
        (confirming_ref, K.PRESENT, kind),
    )
    ok = _sentence(text, refs=tuple(dict.fromkeys((*refs, confirming_ref))))
    assert render_safe_methods((ok,), record=confirmed) == text


def test_planned_record_never_becomes_executed_prose() -> None:
    record = _record(
        ("fact:design", K.PRESENT, F.GENERIC),
        ("fact:randomisation", K.PRESENT, F.RANDOMISATION),
    )
    past = _sentence(
        "Dams were randomised to vehicle or drug.",
        refs=("fact:design", "fact:randomisation"),
    )
    with pytest.raises(ValueError, match="PLANNED record into executed prose"):
        render_safe_methods((past,), record=record)
    executed_mode = _sentence("Allocation unit: dam.", mode=M.EXECUTED)
    with pytest.raises(ValueError, match="PLANNED record into executed prose"):
        render_safe_methods((executed_mode,), record=record)
    executed_record = _record(
        ("fact:design", K.PRESENT, F.GENERIC),
        ("fact:randomisation", K.PRESENT, F.RANDOMISATION),
        phase=SafeMethodsRecordPhase.EXECUTED,
    )
    assert render_safe_methods((past,), record=executed_record) == past.text


@pytest.mark.parametrize(
    "text",
    [
        "The experimental unit is the dam.",
        "The experimental unit was derived as the litter.",
        "L'unità sperimentale è la madre.",
    ],
)
def test_record_mode_never_states_the_experimental_unit_as_derived(text: str) -> None:
    record = _record(("fact:design", K.PRESENT, F.GENERIC))
    with pytest.raises(ValueError, match="experimental unit as derived"):
        render_safe_methods((_sentence(text),), record=record)


@pytest.mark.parametrize(
    "text",
    [
        "Data should be analysed with a mixed-effects model.",
        "A two-sample t-test is recommended.",
        "Groups will be compared using ANOVA.",
    ],
)
def test_record_mode_never_recommends_a_test(text: str) -> None:
    record = _record(("fact:design", K.PRESENT, F.GENERIC))
    with pytest.raises(ValueError, match="cannot recommend"):
        render_safe_methods((_sentence(text),), record=record)
    handoff = _sentence(
        "The statistical analysis is handed off to a biostatistician; this draft names no "
        "test or model."
    )
    assert render_safe_methods((handoff,), record=record) == handoff.text


def test_italian_forbidden_phrases_are_rejected() -> None:
    with pytest.raises(ValidationError, match="biological replicates"):
        _sentence("I cuccioli sono repliche biologiche.")
    with pytest.raises(ValidationError, match="validated design"):
        _sentence("Questo è un disegno validato.")
    with pytest.raises(ValidationError, match=r"assertive executed prose|independently assigned"):
        _sentence(
            "Le madri sono assegnate indipendentemente.",
            mode=M.CONDITIONAL_DRAFT,
            state=K.UNKNOWN,
        )
