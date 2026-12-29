"""Tests against the real Project 1 checkpoint in models/latenet.pt."""

import pytest
from fastapi.testclient import TestClient

from pulse_api import app as app_module
from pulse_api.app import app
from pulse_api.schemas import PredictRequest

VALID = {
    "route_id": "111",
    "stop_id": "110",
    "direction_id": "Inbound",
    "scheduled": "2026-06-16T08:10:00",
    "time_point_order": 5,
    "point_type": "Midpoint",
    "standard_type": "Schedule",
}


@pytest.fixture(scope="module")
def client():
    # The with block runs the lifespan hook, so the model loads once
    # for the whole test module.
    with TestClient(app) as test_client:
        yield test_client


def test_health_reports_model_loaded(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["model_loaded"] is True
    assert data["model_version"]
    assert data["loaded_at"]


def test_predict_probability_in_range_and_verdict_matches_threshold(client):
    response = client.post("/predict", json=VALID)
    assert response.status_code == 200
    data = response.json()
    assert 0.0 <= data["probability"] <= 1.0
    assert data["is_late"] == (data["probability"] >= data["threshold"])
    assert data["unknown_fields"] == []
    assert data["latency_ms"] >= 0


def test_predict_is_deterministic(client):
    first = client.post("/predict", json=VALID).json()
    second = client.post("/predict", json=VALID).json()
    assert first["probability"] == second["probability"]


def test_rush_hour_midpoint_scores_higher_than_early_startpoint(client):
    rush = client.post("/predict", json=VALID).json()
    early = client.post(
        "/predict",
        json={
            **VALID,
            "scheduled": "2026-06-16T05:10:00",
            "point_type": "Startpoint",
            "time_point_order": 1,
        },
    ).json()
    assert rush["probability"] > early["probability"]


def test_unknown_route_is_flagged_not_rejected(client):
    response = client.post("/predict", json={**VALID, "route_id": "NOPE"})
    assert response.status_code == 200
    assert response.json()["unknown_fields"] == ["route_id"]


@pytest.mark.parametrize(
    "bad_body",
    [
        {**VALID, "direction_id": "Sideways"},          # made-up direction
        {**VALID, "time_point_order": 0},               # position of zero
        {**VALID, "scheduled": "not-a-time"},           # unparseable time
        {k: v for k, v in VALID.items() if k != "stop_id"},  # missing field
    ],
)
def test_bad_bodies_get_422(client, bad_body):
    assert client.post("/predict", json=bad_body).status_code == 422


def test_api_key_enforced_on_predict_not_health(client, monkeypatch):
    # The module read the environment once at import, so patch the
    # module variable rather than the environment.
    monkeypatch.setattr(app_module, "PULSE_API_KEY", "test-key")
    assert client.post("/predict", json=VALID).status_code == 401
    assert client.post(
        "/predict", json=VALID, headers={"X-API-Key": "wrong"}
    ).status_code == 401
    assert client.post(
        "/predict", json=VALID, headers={"X-API-Key": "test-key"}
    ).status_code == 200
    assert client.get("/health").status_code == 200


def test_scheduled_time_calendar_features():
    # 2026-06-16 is a Tuesday: weekday() Monday=0 gives 1.
    frame = PredictRequest(**VALID).to_frame()
    row = frame.iloc[0]
    assert row["day_of_week"] == 1
    assert row["hour"] == 8
    assert row["minute_of_day"] == 8 * 60 + 10


def test_ci_red_evidence():
    assert False, "deliberate red run for CI evidence"
