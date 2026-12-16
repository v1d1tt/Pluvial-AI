"""One whole address run through the real routes and the real agent loop,
with no network and no keys.

- Mireye: `fixtures/mireye_batch_brenham.json` is the batch response of a
  real 9-point run (values copied from that run's database rows).
- Model: `fixtures/llm/` holds the real Gemini replies to every request this
  run makes, keyed by a hash of the request body (see pluvial.llm). The
  Agents SDK runs for real; only the HTTP answers are played back. A changed
  prompt changes the hash and fails the test, so the recording cannot go
  stale quietly.

To record again (uses the model key, no Mireye lookup):

    cd backend && LLM_RECORD_DIR=tests/fixtures/llm uv run pytest tests/test_analyze_flow.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pluvial import analyze, llm
from pluvial.api import analyze_routes
from pluvial.mireye.accounts import MireyeClientPool
from pluvial.mireye.client import MireyeAccount, MireyeClient
from pluvial.mireye.lookups import LookupLedger

FIXTURES = Path(__file__).parent / "fixtures"
BATCH = FIXTURES / "mireye_batch_brenham.json"
LLM_DIR = FIXTURES / "llm"


class _Resp:
    def __init__(self, body):
        self.status_code, self._body, self.text, self.headers = 200, body, "", {}

    def json(self):
        return self._body

    def raise_for_status(self):
        pass


@pytest.fixture()
def recorded(database_url, monkeypatch):
    if not BATCH.exists():
        pytest.fail(f"missing {BATCH.name}: see this file's docstring")
    recording = json.loads(BATCH.read_text())
    geo = recording["geocoded"]
    sent: list[dict] = []

    monkeypatch.setattr(analyze, "_nominatim", lambda address, timeout: analyze.Geocoded(
        geo["lat"], geo["lon"], geo["label"]))
    monkeypatch.setattr(analyze, "ensure_moisture", lambda plan: -1)  # NOAA is not under test

    def pool():
        p = MireyeClientPool(accounts=[MireyeAccount(label="recorded", api_key="none")])
        client = MireyeClient(p.accounts[0], ledger=LookupLedger(database_url))

        def post(path, json=None, headers=None):
            sent.append({"path": path, "n": len(json.get("locations", []))})
            return _Resp(recording["response"])

        monkeypatch.setattr(client._client, "post", post)
        monkeypatch.setattr(client, "_respect_rate_limit", lambda: None)
        p._clients[p.accounts[0].label] = client
        return p

    monkeypatch.setattr(analyze_routes, "MireyeClientPool", pool)

    if os.environ.get("LLM_RECORD_DIR"):
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).parents[1] / ".env")
    else:
        monkeypatch.setenv("LLM_REPLAY_DIR", str(LLM_DIR))
    llm.configure()
    monkeypatch.setattr(analyze_routes, "_model_check", None)
    return {"address": recording["address"], "sent": sent}


def _events(response) -> list[dict]:
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


def test_a_recorded_address_run_completes_and_the_rerun_is_free(recorded):
    from pluvial.api.app import app

    client = TestClient(app)  # no `with`: the lifespan (init_db, llm.configure) is done by the fixture

    plan = client.post("/analyze/plan", json={"address": recorded["address"]}).json()
    assert plan["n_points"] == 9
    assert plan["lookups_needed"] == 9
    assert plan["lookups_left"] == 450

    run = client.post(f"/analyze/run?location_id={plan['location_id']}")
    events = _events(run)
    errors = [e["payload"] for e in events if e["type"] == "error"]
    assert errors == []
    assert events[-1]["type"] == "done"
    rulings = [e for e in events if e["type"] == "ruling"]
    assert sorted(e["lane"] for e in rulings) == ["foundation", "service_lines", "subsidence"]
    assert events[-1]["lookups_spent"] == 9
    assert recorded["sent"] == [{"path": "/v1/fetch/batch", "n": 9}]
    assert LookupLedger().used_this_month() == 9

    # The same address again: every point is cached, so no lookup is needed.
    again = client.post("/analyze/plan", json={"address": recorded["address"]}).json()
    assert again["lookups_needed"] == 0
    assert again["lookups_left"] == 441
