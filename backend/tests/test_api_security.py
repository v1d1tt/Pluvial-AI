"""The local-only API surface: no GET route fetches from Mireye, CORS lets
only the local frontend in, inputs are capped, and keys never reach a log
line or an error message.

TestClient is used without `with`, so the app's lifespan (database setup,
model client) does not run: these tests need neither.
"""
from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from pluvial.api.app import app

LLM_CANARY = "llm-canary-7f3a9c2e1b5d"
MIREYE_CANARY = "mireye-canary-4e8b2d6f0a1c"


@pytest.fixture()
def client():
    return TestClient(app)


# --- removed GET routes --------------------------------------------------------


@pytest.mark.parametrize("path", [
    "/analyze/run?location_id=1",
    "/chat/confirm?session_id=s&pending_id=p",
])
def test_routes_that_fetch_do_not_answer_get(client, path):
    """A GET can be fired by a link, a prefetch or an <img>. Only POST may
    start a fetch."""
    assert client.get(path).status_code == 405


def _routes() -> dict[str, set[str]]:
    """Every route with its methods. Read from the OpenAPI schema, because
    FastAPI 0.141 keeps included routers' routes out of `app.routes`."""
    return {path: {m.upper() for m in ops} for path, ops in app.openapi()["paths"].items()}


def test_every_route_that_can_fetch_is_post_only():
    routes = _routes()
    for path in ("/analyze/run", "/chat/confirm"):
        assert routes[path] == {"POST"}, path


def test_every_endpoint_has_a_row():
    """docs/security/endpoints.md must list every route the app serves."""
    from pathlib import Path

    table = (Path(__file__).parents[2] / "docs/security/endpoints.md").read_text()
    rows = {
        (cells[1], cells[2])
        for line in table.splitlines()
        if line.startswith("| ") and len(cells := [c.strip() for c in line.split("|")]) > 3
    }
    served = {(method, path) for path, methods in _routes().items() for method in methods}
    for method, path in served:
        assert (method, path) in rows, f"{method} {path} has no row in docs/security/endpoints.md"
    # And no row for a route that is gone: the table must not promise rules
    # for something the app no longer serves.
    rows.discard(("Method", "Path"))
    rows = {r for r in rows if not set(r[0]) <= {"-"}}  # the header rule line
    assert rows <= served, f"rows with no route: {sorted(rows - served)}"


# --- CORS ----------------------------------------------------------------------


def _preflight(client, origin):
    return client.options("/analyze/plan", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })


def test_cors_allows_the_local_frontend(client):
    r = _preflight(client, "http://localhost:3000")
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost:3001", "null"])
def test_cors_refuses_any_other_origin(client, origin):
    r = _preflight(client, origin)
    assert r.headers.get("access-control-allow-origin") is None


# --- input caps ------------------------------------------------------------------


def test_an_overlong_address_is_refused_before_any_work(client):
    assert client.post("/analyze/plan", json={"address": "x" * 201}).status_code == 422


def test_an_overlong_chat_message_is_refused(client):
    r = client.post("/chat", json={"session_id": "s", "location_id": 1, "message": "x" * 2001})
    assert r.status_code == 422


# --- keys never in logs or messages ---------------------------------------------


def test_a_failed_model_check_does_not_show_the_key(monkeypatch, capsys, caplog):
    """The model check's failure text is shown on screen and in ./demo.sh
    --check. Point it at a closed port with a canary key and check the
    canary appears nowhere."""
    from pluvial import llm

    monkeypatch.setenv("LLM_API_KEY", LLM_CANARY)
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1/")
    caplog.set_level(logging.DEBUG)

    result = asyncio.run(llm.model_check())

    assert result["ok"] is False
    out = capsys.readouterr()
    everything = str(result) + out.out + out.err + caplog.text
    assert LLM_CANARY not in everything


def test_mireye_retries_and_errors_do_not_show_the_key(monkeypatch, capsys, caplog):
    from pluvial.mireye.client import MireyeAccount, MireyeClient, MireyeError

    caplog.set_level(logging.DEBUG)
    client = MireyeClient(MireyeAccount(label="t", api_key=MIREYE_CANARY), base_url="http://127.0.0.1:9")
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(client, "_respect_rate_limit", lambda: None)

    with pytest.raises(MireyeError) as failure:
        client.quote(["elevation"])

    out = capsys.readouterr()
    assert MIREYE_CANARY not in out.out + out.err + caplog.text + str(failure.value)
    client.close()


def test_the_mireye_key_is_sent_only_as_a_header():
    """Keys in a URL end up in access logs and proxies. The key must go in
    the Authorization header, never the query string."""
    from pluvial.mireye.client import MireyeAccount, MireyeClient

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    client = MireyeClient(MireyeAccount(label="t", api_key=MIREYE_CANARY))
    client._client = httpx.Client(
        base_url="https://api.mireye.com", transport=httpx.MockTransport(handler),
        headers={"Authorization": f"Bearer {MIREYE_CANARY}"},
    )
    client.quote(["elevation"])
    assert MIREYE_CANARY not in str(seen[0].url)


# --- cross-site requests -------------------------------------------------------


@pytest.mark.parametrize("path", [
    "/analyze/run?location_id=1",
    "/chat/confirm?session_id=s&pending_id=p",
    "/analyze/plan",
])
@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://localhost:3001"])
def test_a_post_from_another_site_is_refused_before_the_route_runs(client, monkeypatch, path, origin):
    # A no-cors "simple" POST gets no preflight; the Origin check must stop it.
    from pluvial.api import analyze_routes

    def must_not_run(*args, **kwargs):
        raise AssertionError("the route ran for a cross-site request")

    monkeypatch.setattr(analyze_routes, "_analysis_events", must_not_run)
    monkeypatch.setattr(analyze_routes.analyze, "plan", must_not_run)
    r = client.post(path, headers={"Origin": origin, "content-type": "text/plain"}, content="x")
    assert r.status_code == 403


def test_a_post_from_the_local_frontend_reaches_the_route(client):
    r = client.post("/analyze/plan", headers={"Origin": "http://localhost:3000"}, json={"address": "x"})
    assert r.status_code == 422  # the route's own validation ran


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8811", "192.168.1.5"])
def test_a_request_for_another_host_name_is_refused(client, host):
    # DNS rebinding sends the attacker's host name to 127.0.0.1.
    assert client.get("/healthz", headers={"Host": host}).status_code == 400
