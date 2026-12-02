"""POST /v1/prospective/in-vivo/plan su un'app FastAPI propria (route non ancora cablata)."""

from __future__ import annotations

from typing import Any

import pytest

PAYLOAD: dict[str, Any] = {
    "template_id": "dam_litter",
    "title": "Prenatal exposure pilot",
    "factor_id": "treatment",
    "factor_levels": ["vehicle", "drug"],
    "endpoint_id": "body_weight",
    "timepoint_id": "P21",
    "allocation_units_per_level": 4,
    "pups_per_litter": 3,
    "cohort_ids": ["C1", "C2"],
    "block_by": ["cohort"],
    "seed": 11,
}


@pytest.fixture()
def client() -> Any:
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ntruth.prospective.api_routes import IN_VIVO_PLAN_ROUTE, register_in_vivo_tools

    api = FastAPI()
    register_in_vivo_tools(api)
    paths = {getattr(route, "path", None) for route in api.routes}
    assert IN_VIVO_PLAN_ROUTE in paths
    assert "/v1/prospective/d0/compile" not in paths
    return TestClient(api)


def test_plan_is_issued_and_reproducible(client: Any) -> None:
    first = client.post("/v1/prospective/in-vivo/plan", json=PAYLOAD)
    second = client.post("/v1/prospective/in-vivo/plan", json=PAYLOAD)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body == second.json()
    assert body["contract"] == "NTRUTH_IN_VIVO_PLANNING_AID"
    assert body["scientific_validation_status"] == "not_performed"
    assert body["derivation_lane_status"] == "NOT_SUPPORTED_FOR_IN_VIVO_PROFILES"
    assert body["declared_units"]["status"] == "DECLARED_NOT_DERIVED"
    entries = body["randomisation"]["entries"]
    assert [entry["allocation_unit_id"] for entry in entries] == [
        f"DAM-{i:03d}" for i in range(1, 9)
    ]
    assert {entry["stratum"] for entry in entries} == {"cohort=C1", "cohort=C2"}
    assert body["sample_sheet_csv"].splitlines()[1].startswith("PUP-001-01,DAM-001,LIT-001")
    assert body["methods_draft"].startswith("# Prospective Methods draft")


def test_incoherent_plan_is_a_coded_422(client: Any) -> None:
    response = client.post("/v1/prospective/in-vivo/plan", json={**PAYLOAD, "sexes": ["F", "M"]})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert [item["type"] for item in detail] == ["dam_litter_sex"]
    assert detail[0]["ctx"]["message_it"] and detail[0]["ctx"]["message_en"]


def test_invalid_power_link_is_a_coded_422(client: Any) -> None:
    response = client.post(
        "/v1/prospective/in-vivo/plan",
        json={**PAYLOAD, "power_plan": {"family": "T_TWO_SAMPLE"}},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "power_plan_invalid"
    assert detail["message_it"] and detail["message_en"]
