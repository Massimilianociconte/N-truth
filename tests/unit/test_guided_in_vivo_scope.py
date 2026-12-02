"""BUG 1: unita in vivo nel builder guidato per colture cellulari.

Prima un draft con madre/nidiata/gabbia nei campi di unita veniva costruito ed
etichettato ``simple_cell_culture``. Ora il draft e bloccato con un errore
tipizzato e un messaggio IT/EN che rimanda allo strumento in vivo; la sorgente
biologica (anche "mouse embryonic fibroblasts") resta libera.
"""

from __future__ import annotations

from typing import Any

import pytest
import test_prd_v8_quick_design_guided_builder as guided_fixture
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ntruth.quick_design import guided as g

UNIT_FIELDS = (
    "planned_unit_type",
    "assignment_unit_type",
    "application_unit_type",
    "effective_exposure_unit_type",
)


def _provided(value: str) -> g.GuidedTextAnswer:
    return g.GuidedTextAnswer(status="PROVIDED", value=value)


def _draft_with(**updates: Any) -> g.GuidedQuickDesignDraft:
    base = guided_fixture._draft().model_dump(mode="python")
    base.update(updates)
    return g.GuidedQuickDesignDraft.model_validate(base)


def _dam_litter_updates() -> dict[str, Any]:
    dams = tuple(f"DAM-{index:03d}" for index in range(1, 9))
    return {
        "source_description": _provided("Time-mated C57BL/6J dams"),
        "biological_source_unit_type": _provided("dam"),
        "candidate_unit_type": _provided("dam"),
        "assignment_unit_type": _provided("dam"),
        "assignment_unit_ids": g.GuidedIdSetAnswer(status="PROVIDED", values=dams),
        "application_unit_type": _provided("dam"),
        "application_unit_ids": g.GuidedIdSetAnswer(status="PROVIDED", values=dams),
        "effective_exposure_unit_type": _provided("litter"),
        "exposed_unit_ids": g.GuidedIdSetAnswer(
            status="PROVIDED", values=tuple(item.replace("DAM", "LIT") for item in dams)
        ),
        "planned_unit_type": _provided("dam"),
    }


def _single_error(exc: ValidationError) -> dict[str, Any]:
    errors = [item for item in exc.errors() if item["type"] == g.GUIDED_IN_VIVO_UNITS_ERROR_TYPE]
    assert len(errors) == 1, exc.errors()
    return dict(errors[0])


def test_spike_dam_litter_draft_is_blocked_not_mislabelled() -> None:
    with pytest.raises(ValidationError) as caught:
        _draft_with(**_dam_litter_updates())
    error = _single_error(caught.value)
    context = error["ctx"]
    assert set(context["fields"]) == set(UNIT_FIELDS)
    assert {"dam", "litter"} <= set(context["terms"])
    assert context["template_id"] == "simple_cell_culture"
    assert "ntruth plan-in-vivo" in context["planning_aid"]
    assert "/v1/prospective/in-vivo/plan" in context["planning_aid"]
    # Messaggio in linguaggio semplice, in italiano e in inglese.
    assert "solo per colture cellulari" in context["message_it"]
    assert "cell cultures only" in context["message_en"]
    assert context["message_it"] in error["msg"] and context["message_en"] in error["msg"]


@pytest.mark.parametrize(
    "value",
    [
        "animal",
        "animals",
        "mouse",
        "mice",
        "rat",
        "Rats",
        "dam",
        "dams",
        "litter",
        "pup",
        "pups",
        "cage",
        "pen",
        "topo",
        "topi",
        "ratto",
        "madre",
        "nidiata",
        "cucciolo",
        "cuccioli",
        "gabbia",
        "dam_cage",
        "per-dam",
        "individual mouse",
        "Gabbia (stabulazione)",
    ],
)
@pytest.mark.parametrize("field_name", UNIT_FIELDS)
def test_each_in_vivo_term_in_each_unit_field_is_blocked(field_name: str, value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        _draft_with(**{field_name: _provided(value)})
    assert _single_error(caught.value)["ctx"]["fields"] == [field_name]


@pytest.mark.parametrize(
    "value",
    [
        "mouse embryonic fibroblasts",
        "rat hepatocyte culture",
        "primary mouse neurons",
        "fibroblasti embrionali di topo",
        "well",
        "culture_preparation",
        # Nessuna corrispondenza per sottostringa.
        "rate_group",
        "open_container",
        "damage_zone",
        "separate_flask",
        "pending_batch",
    ],
)
def test_cell_culture_or_unrelated_values_are_not_false_positives(value: str) -> None:
    draft = _draft_with(assignment_unit_type=_provided(value))
    assert draft.assignment_unit_type.value == value


def test_biological_source_may_name_an_animal() -> None:
    """La sorgente non e un campo di unita controllato: colture primarie da topo."""

    draft = _draft_with(
        source_description=_provided("Mouse embryonic fibroblasts from three mice"),
        preparation_description=_provided("One culture preparation per mouse"),
        biological_source_unit_type=_provided("mouse"),
        candidate_unit_type=_provided("well"),
    )
    assert draft.template_id == "simple_cell_culture"
    assert draft.biological_source_unit_type.value == "mouse"


def test_unit_term_helper_is_token_based() -> None:
    assert g.in_vivo_unit_terms("dam_cage") == ("dam", "cage")
    assert g.in_vivo_unit_terms("mouse embryonic fibroblasts") == ()
    assert g.in_vivo_unit_terms("rate") == ()
    assert g.in_vivo_unit_terms(None) == ()
    findings = g.guided_in_vivo_unit_findings(
        {"planned_unit_type": "mice", "assignment_unit_type": "well"}
    )
    assert findings == (("planned_unit_type", ("mice",)),)


def test_api_returns_a_coded_validation_block() -> None:
    from ntruth.api.app import create_app

    client = TestClient(create_app(), base_url="http://127.0.0.1")
    draft = guided_fixture._draft().model_dump(mode="json")
    draft["assignment_unit_type"] = {"status": "PROVIDED", "value": "dam"}
    draft["planned_unit_type"] = {"status": "PROVIDED", "value": "litter"}
    response = client.post(
        "/v8/quick-design/build-submission",
        json={"action": "PREVIEW", "draft": draft},
    )
    assert response.status_code == 422, response.text
    blocks = [
        item
        for item in response.json()["detail"]
        if item["type"] == g.GUIDED_IN_VIVO_UNITS_ERROR_TYPE
    ]
    assert len(blocks) == 1
    assert blocks[0]["ctx"]["fields"] == ["planned_unit_type", "assignment_unit_type"]
    assert "plan-in-vivo" in blocks[0]["ctx"]["planning_aid"]
