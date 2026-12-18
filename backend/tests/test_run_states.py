"""The run lifecycle of one plan, as named states.

A location moves planned -> fetched -> ruled (`dal.location_phase`). Only a
planned location may run, and only one request may run it at a time. These
tests use the recorded Mireye batch and model replies: no network, no keys.
"""
from __future__ import annotations

import psycopg
from fastapi.testclient import TestClient

from pluvial.api import analyze_routes
from pluvial.memory import dal
from test_analyze_flow import _events, recorded  # noqa: F401  (pytest fixture)


def _client() -> TestClient:
    from pluvial.api.app import app

    return TestClient(app)


def _phase(location_id: int) -> str:
    with dal.connect() as con:
        return dal.location_phase(con, location_id)


def test_a_plan_moves_from_planned_to_ruled_and_the_api_says_so(recorded):  # noqa: F811
    client = _client()
    plan = client.post("/analyze/plan", json={"address": recorded["address"]}).json()
    lid = plan["location_id"]
    assert _phase(lid) == "planned"
    assert client.get(f"/analyze/{lid}").json()["phase"] == "planned"

    events = _events(client.post(f"/analyze/run?location_id={lid}"))
    assert events[-1]["type"] == "done"
    assert _phase(lid) == "ruled"
    assert client.get(f"/analyze/{lid}").json()["phase"] == "ruled"


def test_a_ruled_plan_cannot_run_again(recorded):  # noqa: F811
    client = _client()
    lid = client.post("/analyze/plan", json={"address": recorded["address"]}).json()["location_id"]
    _events(client.post(f"/analyze/run?location_id={lid}"))
    sent_before = list(recorded["sent"])

    again = _events(client.post(f"/analyze/run?location_id={lid}"))
    assert [e["type"] for e in again] == ["error"]
    assert "already been fetched (ruled)" in again[0]["payload"]["message"]
    assert recorded["sent"] == sent_before  # no second Mireye call


def test_a_plan_that_is_running_elsewhere_is_refused_without_a_fetch(recorded, database_url):  # noqa: F811
    client = _client()
    lid = client.post("/analyze/plan", json={"address": recorded["address"]}).json()["location_id"]

    # Another request holds the run lock for this plan.
    with psycopg.connect(database_url, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s, %s)", (analyze_routes.RUN_LOCK_CLASS, lid))
        events = _events(client.post(f"/analyze/run?location_id={lid}"))

    assert [e["type"] for e in events] == ["error"]
    assert "already running" in events[0]["payload"]["message"]
    assert recorded["sent"] == []
    assert _phase(lid) == "planned"

    # The lock is freed with the other connection: now the run goes through.
    events = _events(client.post(f"/analyze/run?location_id={lid}"))
    assert events[-1]["type"] == "done"
