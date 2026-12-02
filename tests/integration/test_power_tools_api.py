"""Rotte /v1/power/{calculate,effect-size,curve,justification} su un'app FastAPI dedicata."""

from __future__ import annotations

import pytest


@pytest.fixture()
def client():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx2")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from ntruth.power.api_routes import register_power_tools

    api = FastAPI()
    register_power_tools(api)
    return TestClient(api, base_url="http://127.0.0.1")


BASE = {"family": "t2", "effect": 0.5, "treatment_assigned_independently": True}


def test_calculate_exposes_headline_numbers(client) -> None:
    response = client.post("/v1/power/calculate", json={**BASE, "dropout": 0.1})
    assert response.status_code == 200, response.text
    body = response.json()
    # scipy.stats.nct bracket: power(63/63) < 0.8 <= power(64/64)
    assert body["required_total_eu"] == 128
    assert body["required_per_group"] == [64, 64]
    assert body["required_total_with_dropout"] == 143
    assert body["strategy"] == "HANDOFF_ONLY"
    result = body["power_result"]
    assert result["ok"] is True
    assert result["scientific_validation_status"] == "not_performed"
    assert result["plan"]["strategy"] == "HANDOFF_ONLY"
    assert result["summary"]["it"] and result["summary"]["en"]


def test_calculate_eu_gate_returns_409_bilingual(client) -> None:
    response = client.post(
        "/v1/power/calculate", json={**BASE, "treatment_assigned_independently": False}
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "eu_gate_denied"
    assert detail["message_it"] and detail["message_en"]


@pytest.mark.parametrize(
    "mode_fields",
    [
        {"mode": "POST_HOC", "n_per_group": [20, 20]},
        {"mode": "SENSITIVITY", "effect": None, "n_per_group": [8, 8]},
        {"mode": "COMPROMISE", "n_per_group": [20, 20], "q_ratio": 1.0},
    ],
)
def test_every_mode_passes_the_eu_gate(client, mode_fields) -> None:
    payload = {**BASE, **mode_fields}
    assert client.post("/v1/power/calculate", json=payload).status_code == 200
    payload["treatment_assigned_independently"] = False
    assert client.post("/v1/power/calculate", json=payload).status_code == 409


def test_calculate_input_errors_are_422(client) -> None:
    missing = client.post("/v1/power/calculate", json={**BASE, "family": "anova"})
    assert missing.status_code == 422
    assert missing.json()["detail"]["code"] == "missing_design"
    assert missing.json()["detail"]["missing_fields"] == ["n_groups_k"]
    rationale = client.post("/v1/power/calculate", json={**BASE, "effect_source": "PILOT"})
    assert rationale.status_code == 422
    assert rationale.json()["detail"]["code"] == "missing_rationale"
    forged = client.post("/v1/power/calculate", json={**BASE, "assignment_event_id": "forged"})
    assert forged.status_code == 422
    no_answer = client.post("/v1/power/calculate", json={"family": "t2", "effect": 0.5})
    assert no_answer.status_code == 422


def test_effect_size_route(client) -> None:
    response = client.post(
        "/v1/power/effect-size",
        json={
            "kind": "d_from_means",
            "mean1": 10,
            "mean2": 8,
            "sd1": 2,
            "sd2": 2.5,
            "n1": 8,
            "n2": 8,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()["effect_size"]
    # numpy pooled SD reference
    assert body["value"] == pytest.approx(0.8834522085987723, abs=1e-12)
    assert body["formula_name"]["en"]
    assert any("publication bias" in w["en"] for w in body["warnings"])
    bad = client.post("/v1/power/effect-size", json={"kind": "d_from_t", "t": 2.0})
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "invalid_input"


def test_curve_route(client) -> None:
    payload = {**BASE, "n_start": 5, "n_stop": 40, "points": 8}
    response = client.post("/v1/power/curve", json=payload)
    assert response.status_code == 200, response.text
    curve = response.json()["power_curve"]["curve"]
    assert len(curve["points"]) == 8
    assert curve["strategy"] == "HANDOFF_ONLY"
    payload["treatment_assigned_independently"] = False
    assert client.post("/v1/power/curve", json=payload).status_code == 409
    too_many = client.post(
        "/v1/power/curve", json={**BASE, "n_start": 5, "n_stop": 40, "points": 1000}
    )
    assert too_many.status_code == 422


def test_justification_route(client) -> None:
    response = client.post(
        "/v1/power/justification",
        json={
            "request": {**BASE, "dropout": 0.1, "experimental_unit": "mouse"},
            "question": "Does the drug reduce tumour volume?",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    text = body["justification"]
    assert body["required_total_with_dropout"] == 143
    for key in ("markdown_it", "markdown_en", "text_it", "text_en"):
        assert "143" in text[key]
        assert "HANDOFF_ONLY" in text[key]
    assert "Does the drug reduce tumour volume?" in text["markdown_en"]
    blocked = client.post(
        "/v1/power/justification",
        json={"request": {**BASE, "treatment_assigned_independently": False}},
    )
    assert blocked.status_code == 409
