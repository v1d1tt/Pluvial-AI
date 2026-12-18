"""The Houston evaluation surface and the small shared routes: each rule in
their rows of docs/security/endpoints.md, proven with no network and no
keys. Nominatim is replaced by a stub; any other way out fails the test.
"""
from __future__ import annotations

import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from pluvial.api import houston_routes
from pluvial.memory import dal


@pytest.fixture()
def client(database_url, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("a Houston route tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    from pluvial.api.app import app

    return TestClient(app)


class _Nominatim:
    """Stands in for httpx.Client in houston_routes: answers with `hits`."""

    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def __call__(self, *args, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, params=None):
        self.queries.append(params["q"])
        return httpx.Response(200, json=self.hits, request=httpx.Request("GET", url))


def test_health_and_lookup_count(client):
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/lookups").json() == {"used": 0, "limit": 450, "left": 450}


@pytest.mark.parametrize("path", ["/queue", "/verdicts"])
def test_list_routes_answer_and_cap_their_limit(client, path):
    assert client.get(path).status_code == 200
    for bad in ("0", "-1", "501", "abc", "1;DROP TABLE verdicts"):
        assert client.get(f"{path}?limit={bad}").status_code == 422, bad
    assert client.get(f"{path}?limit=500").status_code == 200


@pytest.mark.parametrize("path", ["/segments/999", "/verdicts/999"])
def test_an_unknown_record_is_404(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/segments/abc", "/verdicts/1.5"])
def test_record_ids_are_ints_only(client, path):
    assert client.get(path).status_code == 422


def test_stats_reads_counts_and_never_invents_numbers(client):
    body = client.get("/stats").json()
    assert body["segments_profiled"] == 0
    assert body["soil_usable_rate"] is None  # no division by zero, no made-up rate
    assert set(body["eval"]) >= {"full", "negative_control"}


@pytest.mark.parametrize("address", ["ab", "x" * 201])
def test_a_lookup_address_outside_3_to_200_chars_is_refused_before_any_call(client, monkeypatch, address):
    nominatim = _Nominatim([])
    monkeypatch.setattr(houston_routes.httpx, "Client", nominatim)
    assert client.get("/lookup", params={"address": address}).status_code == 422
    assert nominatim.queries == []


def test_a_lookup_nobody_can_geocode_is_404(client, monkeypatch):
    monkeypatch.setattr(houston_routes.httpx, "Client", _Nominatim([]))
    assert client.get("/lookup", params={"address": "nowhere at all"}).status_code == 404


def test_a_lookup_with_sql_in_it_is_only_text(client, monkeypatch):
    sql = "'; DROP TABLE segments;--"
    nominatim = _Nominatim([{"lat": "29.76", "lon": "-95.37", "display_name": "x"}])
    monkeypatch.setattr(houston_routes.httpx, "Client", nominatim)
    r = client.get("/lookup", params={"address": sql})
    assert r.status_code == 404  # no segment near it; the table is still there
    assert nominatim.queries == [f"{sql}, Houston, TX"]
    with dal.connect() as con:
        assert con.execute("SELECT COUNT(*) AS n FROM segments").fetchone()["n"] == 0
