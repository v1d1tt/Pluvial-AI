"""The address-mode pipeline, from a typed address to nine fetched points.

This is the part that spends Mireye lookups, so it is split at exactly the
point where lookups start being used:

    plan(...)   geocode, build the sample plan, count lookups.  Uses NONE.
    fetch(...)  fetch the planned points (cache first).         Uses lookups.

Nothing calls `fetch` without a user having seen and confirmed a `plan`.
That gate is the same one `MireyeToolWrapper` enforces on agents: the system
may propose a purchase, only a person may authorise one.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import threading
import time
from datetime import datetime, timezone

import httpx
import psycopg

from pluvial.geo.sample_plan import SamplePoint, build_sample_plan
from pluvial.ingest import moisture_sync
from pluvial.ingest.stations import nearest_station
from pluvial.memory import dal
from pluvial.mireye.client import MireyeClient, chunk_locations
from pluvial.mireye.fields import ALL_FIELDS, is_soil_usable
from pluvial.mireye.lookups import LookupLedger, fetch_points, lookups_needed
from pluvial.mireye.profile_job import BatchLocationFailed

NOMINATIM_ENDPOINT = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "pluvial-ai-address-mode/1.0"


class GeocodeFailed(RuntimeError):
    pass


@dataclass
class Geocoded:
    lat: float
    lon: float
    label: str


_nominatim_lock = threading.Lock()
_nominatim_last = 0.0


def _query_key(address: str) -> str:
    return " ".join(address.lower().split())


def geocode(address: str, timeout: float = 10.0, con: psycopg.Connection | None = None) -> Geocoded:
    """Cached geocode. Nominatim's usage policy asks for at most one request
    a second, a real User-Agent, and caching of results; a repeated address
    sends no request at all."""
    key = _query_key(address)
    if con is not None:
        row = con.execute("SELECT lat, lon, label FROM geocode_cache WHERE query_key = %s", (key,)).fetchone()
        if row:
            return Geocoded(row["lat"], row["lon"], row["label"])
    global _nominatim_last
    with _nominatim_lock:
        wait = 1.0 - (time.monotonic() - _nominatim_last)
        if wait > 0:
            time.sleep(wait)
        try:
            hit = _nominatim(address, timeout)
        finally:
            _nominatim_last = time.monotonic()
    if con is not None:
        con.execute(
            """INSERT INTO geocode_cache (query_key, lat, lon, label, fetched_at) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (query_key) DO NOTHING""",
            (key, hit.lat, hit.lon, hit.label, datetime.now(timezone.utc)),
        )
    return hit


def _nominatim(address: str, timeout: float) -> Geocoded:
    """Free-text address to a coordinate, nationally.

    Note the absence of a ", Houston, TX" suffix, which `GET /lookup` still
    appends. Address mode works anywhere, so pinning the query to one city
    would be actively wrong — a Denver address would silently geocode to
    whatever Nominatim thought was closest in Harris County.
    """
    with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
        r = client.get(
            NOMINATIM_ENDPOINT,
            params={"q": address, "format": "json", "limit": 1, "countrycodes": "us"},
        )
        r.raise_for_status()
        hits = r.json()
    if not hits:
        raise GeocodeFailed(f"no US match for {address!r}")
    return Geocoded(float(hits[0]["lat"]), float(hits[0]["lon"]), hits[0].get("display_name", address))


@dataclass
class AnalysisPlan:
    location_id: int
    query_text: str
    label: str
    lat: float
    lon: float
    region_key: str
    station_name: str
    station_distance_m: float
    samples: list[dict[str, Any]]      # sample_id, role, lat, lon
    fields: list[str]
    lookups_needed: int          # planned points not in the cache
    lookups_left: int            # left this month before the request
    lookups_limit: int

    @classmethod
    def from_rows(cls, location: dict[str, Any], samples: list[dict[str, Any]]) -> "AnalysisPlan":
        """The plan a confirmed run works from, rebuilt from the stored
        location and sample rows. It carries only what the fetch and the
        moisture sync read; the station and lookup counts belong to the
        quote, which was already shown."""
        return cls(
            location_id=location["location_id"], query_text=location["query_text"],
            label=location["label"], lat=location["lat"], lon=location["lon"],
            region_key=location["region_key"], station_name="", station_distance_m=0.0,
            samples=[{"sample_id": s["sample_id"], "role": s["role"], "lat": s["lat"], "lon": s["lon"]}
                     for s in samples],
            fields=[], lookups_needed=0, lookups_left=0, lookups_limit=0,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "location_id": self.location_id,
            "query_text": self.query_text,
            "label": self.label,
            "lat": self.lat,
            "lon": self.lon,
            "region_key": self.region_key,
            "station": {"name": self.station_name, "distance_m": round(self.station_distance_m, 1)},
            "samples": self.samples,
            "n_points": len(self.samples),
            "n_fields": len(self.fields),
            "lookups_needed": self.lookups_needed,
            "lookups_left": self.lookups_left,
            "lookups_limit": self.lookups_limit,
        }


def plan(con: psycopg.Connection, address: str, ledger: LookupLedger | None = None) -> AnalysisPlan:
    """Geocode, resolve the region, lay out nine points, and count the
    lookups they need. Uses no lookup.

    Mireye bills one lookup per location that is not in our cache. Its quote
    endpoint is no help here (always $0.00 inside the free tier), so the
    number shown is the count of uncached points and the ledger's count of
    what is left this month.
    """
    ledger = ledger or LookupLedger()
    hit = geocode(address, con=con)
    station, distance_m = nearest_station(hit.lat, hit.lon)

    location_id = dal.create_location(con, address, hit.label, hit.lat, hit.lon, station.station_id)
    points: list[SamplePoint] = build_sample_plan(hit.lat, hit.lon)
    sample_ids = dal.create_samples(con, location_id, [(p.role, p.lat, p.lon) for p in points])
    con.commit()

    needed = lookups_needed([(p.lat, p.lon) for p in points])
    summary = ledger.summary()

    return AnalysisPlan(
        location_id=location_id,
        query_text=address,
        label=hit.label,
        lat=hit.lat,
        lon=hit.lon,
        region_key=station.station_id,
        station_name=station.name,
        station_distance_m=distance_m,
        samples=[
            {"sample_id": sid, "role": p.role, "bearing": p.bearing, "lat": p.lat, "lon": p.lon}
            for sid, p in zip(sample_ids, points)
        ],
        fields=list(ALL_FIELDS),
        lookups_needed=needed,
        lookups_left=summary["left"],
        lookups_limit=summary["limit"],
    )


def fetch_samples(
    con: psycopg.Connection,
    client: MireyeClient,
    plan: AnalysisPlan,
    on_point: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Fetch every planned point (cache first) and write the results to memory.

    Nine points fit in one 25-location batch, so this is normally a single
    call, or none when every point is cached. `on_point` is invoked per point
    as results land, which is what paints the map while the agents are still
    starting up. The record says whether the point came from the cache.
    """
    locations = [(s["sample_id"], s["lat"], s["lon"]) for s in plan.samples]
    fetched: list[dict[str, Any]] = []

    for chunk in chunk_locations(locations, size=25):
        points = fetch_points(
            client,
            [(lat, lon) for _, lat, lon in chunk],
            purpose="address",
            idempotency_key=f"address-{plan.location_id}-{chunk[0][0]}",
        )
        for (sample_id, lat, lon), point in zip(chunk, points):
            # A point Mireye could not answer for must surface as an error,
            # never be written as a point with no soil data.
            if point.error is not None:
                raise BatchLocationFailed(point.error)
            values = point.values
            soil_usable = is_soil_usable(values)
            dal.record_sample_profile(
                con, sample_id, values, soil_usable, "cache" if point.cached else client.account.label,
            )
            record = {
                "sample_id": sample_id, "lat": lat, "lon": lon,
                "profile": values, "soil_usable": soil_usable,
                "cached": point.cached,
                "fetched_at": point.fetched_at.isoformat() if point.fetched_at else None,
            }
            fetched.append(record)
            if on_point:
                on_point(record)
        con.commit()

    return fetched


class MoistureUnavailable(RuntimeError):
    pass


def ensure_moisture(plan: AnalysisPlan) -> int:
    """Make sure this location's region has a moisture series on file.

    Free (NOAA NCEI and the USDM feature service are both keyless) and
    skipped entirely when the region is already current, so repeating a
    query in the same metro costs nothing and waits on nothing.

    Never fatal. The moisture trigger state is a corroborator, not the basis
    of a ruling, and the agents are already told to handle its absence — so
    a slow or failing NOAA must not strand an analysis the user has already
    paid for. It returns -1 to say "tried and could not", which the caller
    reports rather than hides.
    """
    try:
        return moisture_sync.ensure_region(plan.region_key, plan.lat, plan.lon)
    except Exception as e:  # httpx errors, NCEI outages, malformed rows
        print(f"[moisture] {plan.region_key} unavailable, continuing without it: {e}", flush=True)
        return -1
