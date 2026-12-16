"""Mireye spend guard and point cache.

Mireye's Free plan gives 500 Fetch lookups per UTC calendar month, counted
per location (GET /v1/meta/plans). Past that it bills $0.01 per location
from the wallet, or refuses with `free_lookups_exhausted`. The quote
endpoint always says $0.00 inside the free tier and "does not count your
remaining free lookups", and there is no balance endpoint. So the app counts
its own lookups:

    LookupLedger.reserve(n, purpose)   called by MireyeClient before every
                                       fetch. Under a Postgres advisory lock
                                       it sums this month's rows, refuses if
                                       n would pass MIREYE_MONTHLY_LIMIT
                                       (default 450), else writes a row.

A reservation is written before the request and is not given back if the
request fails. Mireye does not bill failed lookups, so the count can only be
too high, never too low. Too high is the safe side.

    fetch_points(client, locations, ...)   cache first, then one batch for
                                           the misses. A point younger than
                                           its fields' smallest ttl_seconds
                                           costs no lookup.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pluvial.mireye.fields import ALL_FIELDS, point_ttl_seconds

DEFAULT_MONTHLY_LIMIT = 450
FREE_LOOKUPS_PER_MONTH = 500
_LOCK_KEY = 0x4D495245  # "MIRE": one advisory lock for the whole ledger
CACHE_DECIMALS = 4      # about 11 m; SSURGO map units are 100 m or more

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def month_start(at: datetime) -> datetime:
    at = at.astimezone(timezone.utc)
    return at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def monthly_limit() -> int:
    raw = os.environ.get("MIREYE_MONTHLY_LIMIT")
    return int(raw) if raw else DEFAULT_MONTHLY_LIMIT


class MonthlyLimitReached(RuntimeError):
    """A fetch would pass this month's lookup limit. Nothing was sent."""

    def __init__(self, needed: int, used: int, limit: int):
        self.needed, self.used, self.limit = needed, used, limit
        super().__init__(
            f"this fetch needs {needed} Mireye lookup(s), but {used} of the {limit} allowed this "
            f"month are used ({max(limit - used, 0)} left). Nothing was fetched. The count resets "
            f"on the 1st (UTC); raise MIREYE_MONTHLY_LIMIT in backend/.env only if you accept "
            f"paid lookups past {FREE_LOOKUPS_PER_MONTH}."
        )


def _connect(database_url: str | None) -> psycopg.Connection:
    from pluvial.memory import dal

    return psycopg.connect(database_url or dal.database_url(), row_factory=dict_row)


class LookupLedger:
    def __init__(self, database_url: str | None = None, limit: int | None = None, clock: Clock = _utc_now):
        self._url = database_url
        self.limit = limit if limit is not None else monthly_limit()
        self._clock = clock

    def used_this_month(self) -> int:
        with _connect(self._url) as con:
            return self._used(con)

    def left(self) -> int:
        return max(self.limit - self.used_this_month(), 0)

    def _used(self, con: psycopg.Connection) -> int:
        row = con.execute(
            "SELECT COALESCE(SUM(locations), 0) AS used FROM mireye_lookups WHERE at >= %s",
            (month_start(self._clock()),),
        ).fetchone()
        return int(row["used"])

    def reserve(self, locations: int, purpose: str) -> None:
        if locations <= 0:
            return
        with _connect(self._url) as con:
            # Transaction-scoped lock: two runs that check at the same moment
            # are serialised, so both cannot see "10 left" and take 9 each.
            con.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
            used = self._used(con)
            if used + locations > self.limit:
                raise MonthlyLimitReached(locations, used, self.limit)
            con.execute(
                "INSERT INTO mireye_lookups (at, locations, purpose) VALUES (%s, %s, %s)",
                (self._clock(), locations, purpose),
            )
            con.commit()

    def summary(self) -> dict[str, int]:
        used = self.used_this_month()
        return {"used": used, "limit": self.limit, "left": max(self.limit - used, 0)}


# --- point cache -------------------------------------------------------------


def _key(lat: float, lon: float) -> tuple[float, float]:
    return round(lat, CACHE_DECIMALS), round(lon, CACHE_DECIMALS)


@dataclass
class PointFetch:
    lat: float
    lon: float
    values: dict[str, Any]
    fetched_at: datetime | None
    cached: bool
    error: dict | None = None   # Mireye's per-location error, if it refused this point


def cached_points(
    locations: list[tuple[float, float]], fields: list[str] = ALL_FIELDS,
    database_url: str | None = None, clock: Clock = _utc_now,
) -> dict[tuple[float, float], dict[str, Any]]:
    """Fresh cache rows for these points that hold every requested field."""
    keys = list({_key(lat, lon) for lat, lon in locations})
    if not keys:
        return {}
    with _connect(database_url) as con:
        rows = con.execute(
            """
            SELECT lat_r, lon_r, profile_json, fetched_at FROM mireye_point_cache
            WHERE (lat_r, lon_r) IN (SELECT * FROM unnest(%s::numeric[], %s::numeric[]))
              AND expires_at > %s
            """,
            ([k[0] for k in keys], [k[1] for k in keys], clock()),
        ).fetchall()
    out = {}
    for r in rows:
        if all(f in r["profile_json"] for f in fields):
            out[(float(r["lat_r"]), float(r["lon_r"]))] = r
    return out


def lookups_needed(locations: list[tuple[float, float]], fields: list[str] = ALL_FIELDS,
                   database_url: str | None = None, clock: Clock = _utc_now) -> int:
    hits = cached_points(locations, fields, database_url, clock)
    return len({_key(lat, lon) for lat, lon in locations} - set(hits))


def _store(points: list[PointFetch], fields: list[str], database_url: str | None, clock: Clock) -> None:
    now = clock()
    expires = now + timedelta(seconds=point_ttl_seconds(fields))
    with _connect(database_url) as con:
        for p in points:
            lat_r, lon_r = _key(p.lat, p.lon)
            con.execute(
                """
                INSERT INTO mireye_point_cache (lat_r, lon_r, profile_json, fetched_at, expires_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (lat_r, lon_r) DO UPDATE
                SET profile_json = EXCLUDED.profile_json, fetched_at = EXCLUDED.fetched_at,
                    expires_at = EXCLUDED.expires_at
                """,
                (lat_r, lon_r, Jsonb(p.values), now, expires),
            )
        con.commit()


def fetch_points(
    client: Any,
    locations: list[tuple[float, float]],
    purpose: str,
    idempotency_key: str,
    fields: list[str] = ALL_FIELDS,
    database_url: str | None = None,
    clock: Clock = _utc_now,
) -> list[PointFetch]:
    """Values for each location, in order: from the cache when fresh, else in
    one batch fetch (the client reserves the lookups first). At most 25
    locations, the batch maximum. Refused points come back with `error` set
    and are not cached."""
    from pluvial.mireye.profile_job import batch_result_error, extract_batch_result

    hits = cached_points(locations, fields, database_url, clock)
    results: list[PointFetch | None] = []
    misses: list[int] = []
    for i, (lat, lon) in enumerate(locations):
        row = hits.get(_key(lat, lon))
        if row is not None:
            results.append(PointFetch(lat, lon, row["profile_json"], row["fetched_at"], cached=True))
        else:
            results.append(None)
            misses.append(i)

    if misses:
        resp = client.fetch_batch(
            fields, [locations[i] for i in misses], idempotency_key=idempotency_key, purpose=purpose,
        )
        entries = resp.get("results") or resp.get("locations") or []
        fresh: list[PointFetch] = []
        now = clock()
        for n, i in enumerate(misses):
            lat, lon = locations[i]
            entry = entries[n] if n < len(entries) else {"ok": False, "error": {"error": "missing_result"}}
            error = batch_result_error(entry)
            if error is not None:
                results[i] = PointFetch(lat, lon, {}, None, cached=False, error=error)
                continue
            point = PointFetch(lat, lon, extract_batch_result(entry), now, cached=False)
            results[i] = point
            fresh.append(point)
        if fresh:
            _store(fresh, fields, database_url, clock)

    return [r for r in results if r is not None]
