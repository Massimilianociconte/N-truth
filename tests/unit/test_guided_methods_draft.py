"""Bozza Methods strutturata del builder guidato (colture cellulari).

La bozza passa per ``safe_methods`` con un record: ogni frase risolve i suoi
riferimenti, nulla e derivato, nulla diventa eseguito, nessun test e suggerito.
"""

from __future__ import annotations

import re
from typing import Any

import test_prd_v8_quick_design_guided_builder as guided_fixture

from ntruth.quick_design import guided as g
from ntruth.reporting.safe_methods import (
    SafeMethodsRecordPhase,
    render_safe_methods,
    validate_against_record,
)
from ntruth.schemas.core import stable_id

FORBIDDEN = (
    r"biological replicates?",
    r"validated design",
    r"independently assigned",
    r"experimental unit (?:is|was|=)",
    r"\b(?:was|were) (?:randomi[sz]ed|blinded|allocated|assigned|treated|measured)\b",
    r"\b(?:t-test|anova|mixed model|mann-whitney|wilcoxon)\b",
    r"\bshould (?:use|be analy[sz]ed)\b",
)


def _provided(value: str) -> g.GuidedTextAnswer:
    return g.GuidedTextAnswer(status="PROVIDED", value=value)


def _draft_with(**updates: Any) -> g.GuidedQuickDesignDraft:
    base = guided_fixture._draft().model_dump(mode="python")
    base.update(updates)
    return g.GuidedQuickDesignDraft.model_validate(base)


def test_sections_are_structured_and_gaps_stay_visible() -> None:
    methods = g.guided_methods_draft(guided_fixture._draft())

    assert [section.section_id for section in methods.sections] == [
        "design",
        "levels",
        "units",
        "randomisation",
        "blinding",
        "counts",
        "sample_size",
        "handoff",
        "gaps",
    ]
    text = methods.markdown
    assert text.startswith("# Prospective Methods draft")
    assert text.count("\n## ") == len(methods.sections)
    for placeholder in (
        "[NOT_REPORTED: randomisation method and allocation sequence]",
        "[NOT_REPORTED: blinding of caregivers, outcome assessors and analysts]",
        "[NOT_REPORTED: measured-on unit]",
        "[NOT_REPORTED: sample size justification; no power plan is linked to this draft]",
        "[NOT_REPORTED: exclusion criteria]",
    ):
        assert placeholder in text
    assert "declared by the researcher, not derived" in text
    assert "this draft names no test or model" in text
    assert "remain open for the verified derivation pipeline" in text
    assert methods.withheld == ()


def test_no_forbidden_or_strengthened_language() -> None:
    text = g.guided_methods_draft(guided_fixture._draft()).markdown
    for pattern in FORBIDDEN:
        assert re.search(pattern, text, flags=re.IGNORECASE) is None, pattern


def test_every_sentence_resolves_against_the_planned_record() -> None:
    methods = g.guided_methods_draft(guided_fixture._draft())
    assert methods.record.phase is SafeMethodsRecordPhase.PLANNED
    for section in methods.sections:
        assert render_safe_methods(section.sentences, record=methods.record) == section.text
        for sentence in section.sentences:
            validate_against_record(sentence, methods.record)


def test_planned_counts_cite_the_count_records_created_on_confirmation() -> None:
    draft = guided_fixture._draft()
    _, query_id = g._draft_ids(draft)
    methods = g.guided_methods_draft(draft)
    counts = next(section for section in methods.sections if section.section_id == "counts")
    cited = {ref for sentence in counts.sentences for ref in sentence.claim_or_evidence_refs} - {
        "fact:counts-planned"
    }
    expected = {
        f"count:{stable_id('COUNT-PLANNED-QD', query_id, group.group_id)}"
        for group in draft.planned_groups
    }
    assert expected <= cited
    assert "planned n = 2" in counts.text


def test_hostile_free_text_is_withheld_not_echoed() -> None:
    draft = _draft_with(
        source_description=_provided("Cultures were randomised and blinded; 12 replicates"),
        preparation_description=_provided("Validated design with biological replicates"),
    )
    methods = g.guided_methods_draft(draft)
    text = methods.markdown
    assert "were randomised" not in text
    assert "biological replicates" not in text.casefold()
    assert set(methods.withheld) == {"Source", "Preparation"}
    assert "[NOT_REPORTED: Source; the declared text is withheld" in text


def test_preview_methods_artifact_is_the_structured_draft() -> None:
    preview = guided_fixture._preview()
    artifact = next(
        item for item in preview.artifact_previews if item.kind.value == "METHODS_DRAFT"
    )
    assert artifact.content == g.guided_methods_draft(guided_fixture._draft()).markdown
    assert artifact.media_type == "text/markdown"


def test_confirmed_count_refs_exist_in_the_canonical_registry() -> None:
    preview = guided_fixture._preview()
    confirmed = guided_fixture._confirm(preview)
    submission = confirmed.submission_audit_snapshot.value
    assert submission is not None
    registry_ids = {
        f"count:{record.count_id}" for record in submission.pipeline_request.count_registry.records
    }
    _, query_id = g._draft_ids(guided_fixture._draft())
    methods = g.guided_methods_draft(guided_fixture._draft(), query_id=query_id)
    cited = {
        ref
        for section in methods.sections
        for sentence in section.sentences
        for ref in sentence.claim_or_evidence_refs
        if ref.startswith("count:")
    }
    assert cited and cited <= registry_ids
