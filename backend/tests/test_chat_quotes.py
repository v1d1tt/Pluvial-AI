"""Chat quotes: the model can only propose a spend, the person confirms it,
and a confirmed quote is honoured once. No network, no keys."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from agents.tool_context import ToolContext
from fastapi.testclient import TestClient

from pluvial.agents import orchestrator
from pluvial.api import chat_routes
from pluvial.api.events import EventStream


def _events(response) -> list[dict]:
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


def test_a_confirmed_quote_is_honoured_once(monkeypatch):
    from pluvial.api.app import app

    monkeypatch.setattr(chat_routes, "MireyeClientPool", lambda: object())
    session = chat_routes._session("tab-1", 1)
    session.pending["location-7"] = orchestrator.PendingSpend(
        pending_id="location-7", kind="analyze_location", lookups_needed=9,
        payload={"location_id": 7, "label": "7 Main St"},
    )
    client = TestClient(app)
    path = "/chat/confirm?session_id=tab-1&pending_id=location-7"

    first = _events(client.post(path))
    assert first[-1]["payload"] == {"handoff": "analyze_run", "location_id": 7}

    second = _events(client.post(path))
    assert [e["type"] for e in second] == ["error"]
    assert second[0]["lane"] == "chat"  # shown in the chat, not on the analysis


@pytest.mark.parametrize("param", ["session_id", "pending_id"])
def test_confirm_ids_are_capped(param):
    from pluvial.api.app import app

    ids = {"session_id": "s", "pending_id": "p", param: "x" * 101}
    r = TestClient(app).post("/chat/confirm", params=ids)
    assert r.status_code == 422


@pytest.mark.parametrize("asked, quoted", [(100_000, 100), (-5, 10), (50, 50)])
def test_the_model_cannot_raise_a_region_search_past_100_lookups(asked, quoted):
    """The budget is clamped on the server, whatever the model asks for."""
    async def emit(event):
        pass

    ctx = SimpleNamespace(pending={}, stream=EventStream(), emit=emit)
    args = json.dumps({"query": "near Austin", "lookup_budget": asked})
    tool_ctx = ToolContext(context=ctx, tool_name="search_region", tool_call_id="c1", tool_arguments=args)
    asyncio.run(orchestrator.search_region.on_invoke_tool(tool_ctx, args))
    [pending] = ctx.pending.values()
    assert pending.lookups_needed == quoted
    assert pending.payload["lookup_budget"] == quoted
