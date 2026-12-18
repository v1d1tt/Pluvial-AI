"""Saved runs: every live run is stored and can be read back for replay.

The recorder wraps the live SSE stream. It must store exactly the events the
browser got, with their time offsets, and it must store a run that failed or
that the browser left, because those are runs too. Reading a saved run needs
no key and no network.

`WRITE_RUN_FIXTURE=1` makes the recorded-run test write the saved run to the
frontend's reducer-test fixture (the same JSON the "Export" button saves):

    cd backend && WRITE_RUN_FIXTURE=1 uv run pytest tests/test_saved_runs.py
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_analyze_flow import _events, recorded  # noqa: F401  (pytest fixture)

from pluvial import llm, saved_runs
from pluvial.api.events import EventStream
from pluvial.memory import dal

FRONTEND_FIXTURE = Path(__file__).parents[2] / "frontend/src/lib/__fixtures__/saved-run-brenham.json"


def _client() -> TestClient:
    from pluvial.api.app import app

    return TestClient(app)  # no `with`: no lifespan, the fixtures set things up


def test_a_live_run_is_saved_with_every_streamed_event(recorded):  # noqa: F811
    client = _client()
    plan = client.post("/analyze/plan", json={"address": recorded["address"]}).json()
    streamed = _events(client.post(f"/analyze/run?location_id={plan['location_id']}"))
    assert streamed[-1]["type"] == "done"

    runs = client.get("/runs").json()
    assert len(runs) == 1
    row = runs[0]
    assert set(row) == {
        "run_id", "location_id", "label", "query_text", "model", "started_at",
        "duration_ms", "status", "lookups_spent", "n_events",
    }
    assert row["status"] == "done"
    assert row["location_id"] == plan["location_id"]
    assert row["label"] == plan["label"]
    assert row["model"] == llm.model_for("reasoning")
    assert row["lookups_spent"] == 9
    assert row["n_events"] == len(streamed)

    run = client.get(f"/runs/{row['run_id']}").json()
    assert set(run) == set(row) | {"plan", "events"}
    # The plan the screen started from, exactly as /analyze/plan returned it.
    assert run["plan"] == plan
    # Every event the browser got, in order, unchanged.
    assert [e["event"] for e in run["events"]] == streamed
    offsets = [e["t_ms"] for e in run["events"]]
    assert all(isinstance(t, int) and t >= 0 for t in offsets)
    assert offsets == sorted(offsets)
    assert run["duration_ms"] == offsets[-1]

    if os.environ.get("WRITE_RUN_FIXTURE"):
        FRONTEND_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FRONTEND_FIXTURE.write_text(json.dumps(run, indent=1) + "\n")


# --- the recorder on its own ---------------------------------------------------


def _frames(*events: tuple[str, dict]) -> list[str]:
    stream = EventStream()
    return [stream.make(t, p).to_sse() for t, p in events]


LOCATION = ("location", {"location_id": 1, "label": "1 Main St", "query_text": "1 main st",
                         "lat": 30.0, "lon": -96.0, "region_key": "X"})


async def _agen(frames):
    for f in frames:
        yield f


class _Clock:
    def __init__(self, *times):
        self.times = list(times)

    def __call__(self):
        return self.times.pop(0)


@pytest.fixture()
def located(database_url):
    """The location row LOCATION points at (ids restart at 1 per test)."""
    with dal.connect() as con:
        assert dal.create_location(con, "1 main st", "1 Main St", 30.0, -96.0, "X") == 1
    return database_url


def _saved(located) -> list[dict]:
    with dal.connect() as con:
        return [saved_runs.get_run(con, r["run_id"]) for r in saved_runs.list_runs(con)]


def _drain(gen):
    async def go():
        return [f async for f in gen]
    return asyncio.run(go())


def test_time_offsets_come_from_when_each_event_was_sent(located):
    frames = _frames(LOCATION, ("stage", {"stage": "fetch"}), ("done", {"location_id": 1}))
    clock = _Clock(100.0, 100.0, 101.25, 104.5)  # start, then one reading per frame
    out = _drain(saved_runs.record(_agen(frames), model="m", clock=clock))
    assert out == frames  # the browser gets the frames unchanged

    [run] = _saved(located)
    assert [e["t_ms"] for e in run["events"]] == [0, 1250, 4500]
    assert run["status"] == "done"
    assert run["model"] == "m"


def test_a_run_that_fails_is_saved_with_its_error(located):
    frames = _frames(LOCATION, ("error", {"message": "Gemini said no"}))
    _drain(saved_runs.record(_agen(frames), model="m"))
    [run] = _saved(located)
    assert run["status"] == "error"
    assert run["events"][-1]["event"]["payload"] == {"message": "Gemini said no"}


def test_a_run_the_browser_left_is_saved_as_incomplete(located):
    frames = _frames(LOCATION, ("stage", {"stage": "fetch"}), ("done", {}))
    gen = saved_runs.record(_agen(frames), model="m")

    async def leave():
        await gen.__anext__()
        await gen.__anext__()
        await gen.aclose()  # what Starlette does when the client disconnects

    asyncio.run(leave())
    [run] = _saved(located)
    assert run["status"] == "incomplete"
    assert len(run["events"]) == 2


def test_a_run_the_browser_left_right_after_done_is_saved_as_done(located):
    # The rulings were recorded before `done` was sent; leaving after it does
    # not make the run incomplete.
    frames = _frames(LOCATION, ("done", {}))
    gen = saved_runs.record(_agen(frames), model="m")

    async def leave():
        await gen.__anext__()
        await gen.__anext__()
        await gen.aclose()

    asyncio.run(leave())
    [run] = _saved(located)
    assert run["status"] == "done"


def test_a_run_that_stops_before_the_location_is_not_saved(located):
    # A failed model check stops the run before anything is on the screen:
    # there is nothing to replay.
    frames = _frames(("error", {"message": "model check failed"}))
    _drain(saved_runs.record(_agen(frames), model="m"))
    assert _saved(located) == []


# --- reading saved runs --------------------------------------------------------


def test_an_unknown_run_is_404(database_url):
    client = _client()
    assert client.get("/runs/999").status_code == 404
    assert client.get("/runs/abc").status_code == 404  # int-only path


def test_reading_saved_runs_needs_no_network_and_no_keys(located, monkeypatch):
    _drain(saved_runs.record(_agen(_frames(LOCATION, ("done", {}))), model="m"))

    # Postgres is reached through libpq, not Python sockets, so this blocks
    # every other way out (Mireye, Gemini, Nominatim, NOAA) and nothing else.
    def no_network(*args, **kwargs):
        raise AssertionError("a replay read tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    for name in ("LLM_API_KEY", "MIREYE_API_KEY_1"):
        assert name not in os.environ

    client = _client()
    [row] = client.get("/runs").json()
    run = client.get(f"/runs/{row['run_id']}").json()
    assert [e["event"]["type"] for e in run["events"]] == ["location", "done"]
