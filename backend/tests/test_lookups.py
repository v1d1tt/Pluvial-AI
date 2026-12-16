"""The Mireye spend guard and the point cache.

Mireye's Free plan has 500 lookups a UTC month, counted per location, and no
balance endpoint. These tests pin the app's own count: a fetch past the
limit is refused before any request is sent, the count resets with the UTC
month, two runs cannot both take the last lookups, and a cached point uses
no lookup.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from pluvial.mireye.accounts import AllAccountsExhausted, MireyeClientPool
from pluvial.mireye.client import FreeLookupsExhausted, MireyeAccount, MireyeClient
from pluvial.mireye.fields import ALL_FIELDS
from pluvial.mireye.lookups import (
    LookupLedger,
    MonthlyLimitReached,
    fetch_points,
    lookups_needed,
    month_start,
)

ACCOUNT = MireyeAccount(label="test", api_key="k")
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def _batch_ok(locations):
    return {"results": [
        {"index": i, "ok": True, "fields": {f: {"value": f"{f}@{lat},{lon}", "source": "test"} for f in ALL_FIELDS}}
        for i, (lat, lon) in enumerate(locations)
    ]}


class _Response:
    def __init__(self, status_code=200, json_body=None, text=""):
        self.status_code = status_code
        self._json = json_body or {}
        self.text = text
        self.headers = {}

    def json(self):
        return self._json

    def raise_for_status(self):
        pass


def _client(monkeypatch, ledger, respond=None):
    """A real MireyeClient (so the ledger check is the real one) whose HTTP
    layer records requests instead of sending them."""
    client = MireyeClient(ACCOUNT, ledger=ledger)
    sent: list[dict] = []

    def post(path, json=None, headers=None):
        sent.append({"path": path, "json": json})
        if respond is not None:
            return respond(path, json)
        locs = [(p["lat"], p["lng"]) for p in json.get("locations", [])]
        return _Response(json_body=_batch_ok(locs))

    monkeypatch.setattr(client._client, "post", post)
    monkeypatch.setattr(client, "_respect_rate_limit", lambda: None)
    return client, sent


# --- monthly limit -------------------------------------------------------------


def test_a_fetch_past_the_monthly_limit_is_refused_before_any_request(database_url, monkeypatch):
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    ledger.reserve(9, "earlier runs")
    client, sent = _client(monkeypatch, ledger)

    with pytest.raises(MonthlyLimitReached) as refused:
        client.fetch_batch(ALL_FIELDS, [(30.0, -95.0), (30.1, -95.1)], purpose="address")

    assert sent == [], "nothing may be sent once the limit would be passed"
    assert (refused.value.needed, refused.value.used, refused.value.limit) == (2, 9, 10)
    assert ledger.used_this_month() == 9, "a refused fetch is not counted"


def test_a_fetch_inside_the_limit_is_counted_per_location(database_url, monkeypatch):
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    client, sent = _client(monkeypatch, ledger)

    client.fetch_batch(ALL_FIELDS, [(30.0, -95.0), (30.1, -95.1), (30.2, -95.2)], purpose="address")

    assert len(sent) == 1
    assert ledger.summary() == {"used": 3, "limit": 10, "left": 7}


def test_the_count_resets_with_the_utc_month(database_url):
    last_month = month_start(NOW) - timedelta(seconds=1)
    LookupLedger(database_url, limit=10, clock=lambda: last_month).reserve(10, "november")

    this_month = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    assert this_month.used_this_month() == 0
    this_month.reserve(10, "december")  # does not raise


def test_the_default_limit_is_450_and_env_overrides_it(database_url, monkeypatch):
    monkeypatch.delenv("MIREYE_MONTHLY_LIMIT", raising=False)
    assert LookupLedger(database_url).limit == 450
    monkeypatch.setenv("MIREYE_MONTHLY_LIMIT", "20")
    assert LookupLedger(database_url).limit == 20


def test_two_runs_cannot_both_take_the_last_lookups(database_url, monkeypatch):
    """Both threads check at the same moment. The advisory lock makes one
    wait for the other's insert; without it both see 10 left and take 6."""
    import pluvial.mireye.lookups as lookups

    barrier = threading.Barrier(2)
    real_used = LookupLedger._used

    def used_then_wait(self, con):
        n = real_used(self, con)
        try:
            barrier.wait(timeout=1)  # test-only pause between check and insert
        except threading.BrokenBarrierError:
            pass  # with the lock held, the other thread never arrives
        return n

    monkeypatch.setattr(lookups.LookupLedger, "_used", used_then_wait)
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    outcomes: list[str] = []

    def take():
        try:
            ledger.reserve(6, "race")
            outcomes.append("ok")
        except MonthlyLimitReached:
            outcomes.append("refused")

    threads = [threading.Thread(target=take) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes) == ["ok", "refused"]
    monkeypatch.setattr(lookups.LookupLedger, "_used", real_used)
    assert ledger.used_this_month() == 6


# --- Mireye's own refusal ------------------------------------------------------


def test_free_lookups_exhausted_from_mireye_is_a_clear_error(database_url, monkeypatch):
    ledger = LookupLedger(database_url, limit=100, clock=lambda: NOW)
    body = '{"error": "free_lookups_exhausted", "message": "free lookups used"}'
    client, _ = _client(monkeypatch, ledger, respond=lambda p, j: _Response(status_code=402, text=body))

    with pytest.raises(FreeLookupsExhausted, match="free lookups are used up"):
        client.fetch_batch(ALL_FIELDS, [(30.0, -95.0)])


def test_a_batch_refused_with_free_lookups_exhausted_stops_the_pool(monkeypatch):
    class Refusing:
        account = ACCOUNT

        def fetch_batch(self, fields, locations, idempotency_key=None, purpose="fetch"):
            return {"results": [{"index": 0, "ok": False, "error": {"error": "free_lookups_exhausted"}}]}

        def close(self):
            pass

    pool = MireyeClientPool(accounts=[ACCOUNT])
    monkeypatch.setattr(pool, "_client", lambda account: Refusing())
    with pytest.raises(AllAccountsExhausted):
        pool.fetch_batch(ALL_FIELDS, [(30.0, -95.0)])


# --- point cache ----------------------------------------------------------------


POINTS = [(29.76043, -95.36980), (29.76100, -95.37000)]


def test_a_cached_point_uses_no_lookup(database_url, monkeypatch):
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    client, sent = _client(monkeypatch, ledger)

    first = fetch_points(client, POINTS, "address", "k1", database_url=database_url, clock=lambda: NOW)
    assert [p.cached for p in first] == [False, False]
    assert ledger.used_this_month() == 2

    later = NOW + timedelta(hours=2)
    second = fetch_points(client, POINTS, "address", "k2", database_url=database_url, clock=lambda: later)
    assert [p.cached for p in second] == [True, True]
    assert [p.values for p in second] == [p.values for p in first]
    assert len(sent) == 1, "the second run sent no request"
    assert ledger.used_this_month() == 2, "the second run used no lookup"
    assert lookups_needed(POINTS, database_url=database_url, clock=lambda: later) == 0


def test_only_the_uncached_points_are_fetched(database_url, monkeypatch):
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    client, sent = _client(monkeypatch, ledger)
    fetch_points(client, POINTS[:1], "address", "k1", database_url=database_url, clock=lambda: NOW)

    mixed = fetch_points(client, POINTS, "address", "k2", database_url=database_url, clock=lambda: NOW)

    assert [p.cached for p in mixed] == [True, False]
    assert [len(r["json"]["locations"]) for r in sent] == [1, 1]
    assert ledger.used_this_month() == 2


def test_a_point_is_refetched_after_its_shortest_field_ttl(database_url, monkeypatch):
    """USGS gauge fields have ttl_seconds = 86400, the shortest of the 23,
    so a point older than a day is fetched again (one lookup)."""
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)
    client, sent = _client(monkeypatch, ledger)
    fetch_points(client, POINTS[:1], "address", "k1", database_url=database_url, clock=lambda: NOW)

    after = NOW + timedelta(days=1, seconds=1)
    again = fetch_points(client, POINTS[:1], "address", "k2", database_url=database_url, clock=lambda: after)

    assert again[0].cached is False
    assert len(sent) == 2


def test_a_refused_point_is_not_cached(database_url, monkeypatch):
    ledger = LookupLedger(database_url, limit=10, clock=lambda: NOW)

    def refuse(path, body):
        return _Response(json_body={"results": [{"index": 0, "ok": False, "error": {"error": "no_data"}}]})

    client, sent = _client(monkeypatch, ledger, respond=refuse)
    out = fetch_points(client, POINTS[:1], "address", "k1", database_url=database_url, clock=lambda: NOW)

    assert out[0].error == {"error": "no_data"}
    assert lookups_needed(POINTS[:1], database_url=database_url, clock=lambda: NOW) == 1
