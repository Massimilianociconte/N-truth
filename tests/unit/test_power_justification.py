"""Giustificazione della numerosita: contenuti obbligatori, lingue, riferimenti chiusi."""

from __future__ import annotations

import pytest

import ntruth
from ntruth.power.errors import PowerBlockedError
from ntruth.power.justification import (
    FAMILY_LABELS,
    REFERENCES,
    PilotAdjustment,
    PilotNote,
    build_justification,
)
from ntruth.power.schema import PowerFamily
from ntruth.power.simple import SimplePowerRequest, run_simple


def _request(**overrides: object) -> SimplePowerRequest:
    payload: dict[str, object] = {
        "family": "t2",
        "effect": 0.5,
        "dropout": 0.1,
        "multiplicity_m": 2,
        "experimental_unit": "topo",
        "treatment_assigned_independently": True,
        "question": "Il farmaco riduce il volume tumorale rispetto al veicolo?",
    }
    payload.update(overrides)
    return SimplePowerRequest.model_validate(payload)


def _build(request: SimplePowerRequest, **kwargs: object):
    return build_justification(request, run_simple(request), **kwargs)  # type: ignore[arg-type]


def test_required_contents_in_both_languages() -> None:
    request = _request()
    result = run_simple(request)
    assert result.ok
    text = build_justification(request, result)
    total = str(result.required_total_eu)
    enrol = str(result.required_total_with_dropout)
    for body in (text.markdown_it, text.text_it):
        assert request.question is not None and request.question in body
        assert "t a due campioni indipendenti" in body
        assert "dichiarata dall'utente" in body
        assert "convenzione di Cohen" in body and "debole" in body
        assert "alpha per confronto 0.025" in body and "Bonferroni" in body
        assert "bilaterale" in body and "allocazione" in body
        assert "topo" in body and "unità sperimentali indipendenti" in body
        assert total in body and enrol in body and "10%" in body
        assert "HANDOFF_ONLY" in body and "not_performed" in body
        assert f"N-Truth {ntruth.__version__}" in body
        assert "Lazic" in body and "ARRIVE" in body
    for body in (text.markdown_en, text.text_en):
        assert "two independent samples t" in body
        assert "declared by the user" in body
        assert "weak planning assumption" in body
        assert "independent experimental units" in body
        assert f"Total to enrol: {enrol}" in body
        assert "Sensitivity table" in body or "SENSITIVITY TABLE" in body
    assert "| d | potenza |" in text.markdown_it
    assert "| d | power |" in text.markdown_en
    assert "## " not in text.text_it and "|---" not in text.text_en
    assert text.render("en", "text") == text.text_en
    assert text.render("it", "markdown") == text.markdown_it
    assert text.strategy == "HANDOFF_ONLY"
    assert text.scientific_validation_status == "not_performed"


def test_sensitivity_rows_show_enrolment_numbers() -> None:
    request = _request()
    result = run_simple(request)
    text = build_justification(request, result)
    for row in result.sensitivity_table:
        assert f"| {row.n_total} |" in text.markdown_en
        assert f"| {row.n_with_dropout} |" in text.markdown_en


def test_references_are_a_closed_list() -> None:
    allowed = set(REFERENCES.values())
    plain = _build(_request())
    assert set(plain.references) <= allowed
    assert not any("Browne" in ref for ref in plain.references)
    assert not any("2009" in ref for ref in plain.references)
    correlation = _build(_request(family="correlation", effect=None, rho1=0.3))
    assert any("Faul, F., Erdfelder, E., Buchner" in ref for ref in correlation.references)
    assert set(correlation.references) <= allowed


def test_browne_only_with_the_sd_upper_limit_option() -> None:
    pilot_request = _request(
        effect=0.62,
        effect_source="PILOT",
        effect_rationale="Pilota interno 2025, 6 topi per gruppo, SD al limite superiore.",
    )
    browne = PilotNote(
        method=PilotAdjustment.BROWNE_SD_UPPER_LIMIT,
        original_value=2.0,
        planning_value=2.51,
        confidence=0.8,
        pilot_n=12,
    )
    with_browne = _build(pilot_request, pilot=browne)
    assert any("Browne" in ref for ref in with_browne.references)
    assert "Browne (1995)" in with_browne.markdown_en
    ci = PilotNote(
        method=PilotAdjustment.D_CONFIDENCE_LOWER_LIMIT,
        original_value=0.9,
        planning_value=0.62,
        confidence=0.8,
    )
    with_ci = _build(pilot_request, pilot=ci)
    assert not any("Browne" in ref for ref in with_ci.references)
    assert "noncentral t" in with_ci.markdown_en
    assert "publication bias" in with_ci.markdown_en


def test_pilot_note_requires_pilot_source() -> None:
    note = PilotNote(
        method=PilotAdjustment.BROWNE_SD_UPPER_LIMIT,
        original_value=2.0,
        planning_value=2.5,
        confidence=0.8,
    )
    with pytest.raises(PowerBlockedError):
        _build(_request(), pilot=note)


def test_blocked_result_has_no_justification() -> None:
    request = _request(treatment_assigned_independently=False)
    result = run_simple(request)
    assert not result.ok
    with pytest.raises(PowerBlockedError) as excinfo:
        build_justification(request, result)
    assert excinfo.value.code == "eu_gate_denied"


def test_no_legal_claims_and_no_test_recommendation() -> None:
    text = _build(_request())
    for body in (text.markdown_it, text.markdown_en):
        lowered = body.lower()
        for word in ("legge", "decreto", "d.lgs", "directive", "direttiva", "2010/63", " law "):
            assert word not in lowered
        assert "we recommend" not in lowered and "si raccomanda" not in lowered


def test_other_modes_and_family_labels() -> None:
    assert set(FAMILY_LABELS) == set(PowerFamily)
    sensitivity = _build(
        _request(mode="SENSITIVITY", effect=None, n_per_group=(8, 8), dropout=0.0, multiplicity_m=1)
    )
    assert "minimum detectable effect" in sensitivity.markdown_en.lower()
    logrank = _build(
        _request(family="logrank", effect=0.7, event_probability=0.6, multiplicity_m=1)
    )
    # verify_power_reference a_priori "LOGRANK required events": ceil Schoenfeld at HR 0.7 = 247
    assert "Required events (Schoenfeld): 247" in logrank.markdown_en
    assert "Schoenfeld" in logrank.markdown_it
