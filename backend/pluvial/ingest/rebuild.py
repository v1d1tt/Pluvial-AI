"""Rebuild the free Houston data from scratch: one command, public sources.

The hackathon data lived in a teammate's Neon database and is gone, so the
backtest starts here:

1. download the Houston 311 extracts (City of Houston, pipe-delimited) and
   the Geofabrik Texas OSM extract, skipping files already complete;
2. parse 311 into DuckDB and snap complaints to OSM street segments;
3. copy complaints and segments into Postgres;
4. sync NOAA NCEI rain and the USDM weekly drought class;
5. print row counts.

No step spends Mireye lookups or model calls.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Callable

import httpx

from pluvial.memory import dal

# The city's 311 page links only the 2022 and month-to-date files, and the
# 2022 link is dead. The yearly "YTD-compressed" files are still served under
# this name (checked 2026-12-16): 2022 322 MB, 2023 342 MB, 2024 422 MB,
# 2026 296 MB; 2025 returned 404.
HOUSTON_311_URL = "https://hfdapp.houstontx.gov/311/311-CRIS-Public-Data-Extract-D365-YTD-compressed-{year}.txt"
GEOFABRIK_TEXAS_URL = "https://download.geofabrik.de/north-america/us/texas-latest.osm.pbf"

DEFAULT_YEARS = (2026,)  # the backtest freezes at 2026-07-15; 2026 alone covers it


def download(
    url: str, dest: Path, transport: httpx.BaseTransport | None = None,
    log: Callable[[str], None] = print, retries: int = 8,
) -> str:
    """Fetch url to dest. Returns 'skipped', 'resumed' or 'downloaded'.

    A partial file is resumed with a Range request: the city's server resets
    long downloads part way (seen at 165 of 296 MB), so a dropped connection
    is retried from where it stopped. The bytes go to dest only; nothing is
    executed."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    started_with = dest.stat().st_size if dest.exists() else 0
    with httpx.Client(timeout=httpx.Timeout(60, read=300), follow_redirects=True, transport=transport) as client:
        head = client.head(url)
        head.raise_for_status()
        total = int(head.headers.get("content-length") or 0)
        # A partial download keeps the validator (ETag, else Last-Modified)
        # of the file it came from in <dest>.validator. "-latest" names and
        # the city's daily YTD files change, so a resume sends If-Range: an
        # unchanged file answers 206, a changed one 200 and is written from
        # the start. A file with no .validator finished earlier and is kept,
        # even if the server's copy has changed since (delete it to refresh).
        tag_path = dest.with_name(dest.name + ".validator")
        if dest.exists() and not tag_path.exists():
            note = "" if started_with == total else f"; the server's copy is now {total:,} bytes, delete to refresh"
            log(f"  {dest.name}: kept ({started_with:,} bytes){note}")
            return "skipped"
        if started_with > total > 0:
            started_with = 0  # the server's file is shorter: it changed
        if started_with == 0:
            dest.unlink(missing_ok=True)
            validator = head.headers.get("etag") or head.headers.get("last-modified")
            if validator:
                tag_path.write_text(validator)
        for attempt in range(retries + 1):
            have = dest.stat().st_size if dest.exists() else 0
            headers = {"Range": f"bytes={have}-"} if have else {}
            if have and tag_path.exists():
                headers["If-Range"] = tag_path.read_text()
            try:
                with client.stream("GET", url, headers=headers) as r:
                    r.raise_for_status()
                    mode = "ab" if have and r.status_code == 206 else "wb"
                    with dest.open(mode) as f:
                        for chunk in r.iter_bytes(1 << 20):
                            f.write(chunk)
                break
            except httpx.TransportError as e:
                if attempt == retries:
                    raise
                log(f"  {dest.name}: {type(e).__name__} at {dest.stat().st_size if dest.exists() else 0:,} bytes, resuming")
    size = dest.stat().st_size
    if total and size == total:
        dest.with_name(dest.name + ".validator").unlink(missing_ok=True)
    if total and size != total:
        raise IOError(f"{dest.name}: got {size:,} of {total:,} bytes; run again to resume")
    log(f"  {dest.name}: {size:,} bytes")
    return "resumed" if started_with else "downloaded"


def row_counts() -> dict[str, int]:
    with dal.connect() as con:
        return dal.data_row_counts(con)


def rebuild(
    data_dir: Path,
    years: tuple[int, ...] = DEFAULT_YEARS,
    moisture_since: date = date(2026, 1, 1),
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    import duckdb

    from pluvial.ingest import houston_311, moisture_sync, osm_pbf, usdm

    raw_311 = data_dir / "raw" / "houston_311"
    pbf = data_dir / "raw" / "osm" / "texas-latest.osm.pbf"
    duck_path = data_dir / "pluvial.duckdb"

    log("1/5 download")
    for year in years:
        download(HOUSTON_311_URL.format(year=year), raw_311 / f"311_{year}.txt", log=log)
    download(GEOFABRIK_TEXAS_URL, pbf, log=log)

    log("2/5 parse 311 and snap to streets")
    if duck_path.exists():
        duck_path.unlink()  # from scratch: the raw table appends
    houston_311.ingest_all(duck_path, raw_311)
    osm_pbf.run(duck_path, pbf)

    log("3/5 copy into Postgres")
    dal.init_db()
    duck = duckdb.connect(str(duck_path))
    duck.execute("INSTALL spatial")
    duck.execute("LOAD spatial")
    sync_duckdb_to_postgres(duck, log=log)
    duck.close()

    log("4/5 rain (NOAA NCEI) and drought (USDM)")
    lookback = (date.today() - moisture_since).days + 90  # 90 more days warm up the antecedent sums
    n_days = moisture_sync.sync(lookback, usdm_fips=usdm.HARRIS_COUNTY_FIPS, init=False)
    log(f"  {n_days} days of moisture history")

    log("5/5 row counts")
    counts = row_counts()
    for name, n in counts.items():
        log(f"  {name}: {n:,}")
    return counts


def sync_duckdb_to_postgres(duck, batch_size: int = 5000, log: Callable[[str], None] = print) -> None:
    """Copy street segments (as unprofiled stubs) and complaints from the
    DuckDB warehouse into Postgres, where the agents and the backtest read
    them. A segment's cached Mireye profile is never touched.

    311 times are Houston wall-clock with no offset. Each is sent with its
    zone name ('2026-07-01 10:00:00 America/Chicago'), which Postgres
    resolves with daylight saving; without it Postgres used the session's
    zone, the Mac's (Asia/Kolkata), and every time was 10.5-11.5 hours off."""
    seg_rows = duck.execute(
        """
        SELECT segment_id, name, highway_class,
               (ST_YMin(geom) + ST_YMax(geom)) / 2 AS lat,
               (ST_XMin(geom) + ST_XMax(geom)) / 2 AS lon
        FROM street_segments
        """
    ).fetchall()
    with dal.connect() as con:
        for i in range(0, len(seg_rows), batch_size):
            dal.upsert_segment_stubs_bulk(con, seg_rows[i : i + batch_size])
    log(f"  synced {len(seg_rows):,} street segment stubs")

    rows = complaint_rows(duck)
    with dal.connect() as con:
        for i in range(0, len(rows), batch_size):
            dal.upsert_complaints_bulk(con, rows[i : i + batch_size])
    log(f"  synced {len(rows):,} complaints")


def complaint_rows(duck) -> list[tuple]:
    """Complaints as upsert_complaints_bulk rows, times tagged with Houston's
    zone (see sync_duckdb_to_postgres)."""
    return duck.execute(
        """
        SELECT case_number, segment_id, incident_case_type, title, status,
               latitude, longitude,
               strftime(created_at, '%Y-%m-%d %H:%M:%S') || ' America/Chicago',
               strftime(closed_at, '%Y-%m-%d %H:%M:%S') || ' America/Chicago'
        FROM complaints
        """
    ).fetchall()
