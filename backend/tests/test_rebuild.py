"""Free-data rebuild: resumable downloads, the USDM drought class (current
point query and past weeks), and the row counts the rebuild reports."""
from __future__ import annotations

from datetime import date

import httpx

from pluvial.ingest import rebuild, usdm
from pluvial.memory import dal

BODY = b"0123456789" * 100  # 1,000 bytes


def _server(seen_ranges: list, etag: str = '"v1"'):
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-length": str(len(BODY)), "etag": etag}
        if request.method == "HEAD":
            return httpx.Response(200, headers=headers)
        rng = request.headers.get("range")
        seen_ranges.append(rng)
        if rng and request.headers.get("if-range") not in (None, etag):
            return httpx.Response(200, content=BODY)  # changed since the partial: whole file
        if rng:
            start = int(rng.removeprefix("bytes=").rstrip("-"))
            return httpx.Response(206, content=BODY[start:])
        return httpx.Response(200, content=BODY)
    return httpx.MockTransport(handler)


def test_download_fetches_then_skips_a_complete_file(tmp_path):
    dest, ranges = tmp_path / "f.txt", []
    assert rebuild.download("https://x.test/f", dest, transport=_server(ranges), log=lambda _: None) == "downloaded"
    assert dest.read_bytes() == BODY
    assert rebuild.download("https://x.test/f", dest, transport=_server(ranges), log=lambda _: None) == "skipped"
    assert ranges == [None]  # the second call sent no GET


def test_download_resumes_a_partial_file(tmp_path):
    dest, ranges = tmp_path / "f.txt", []
    dest.write_bytes(BODY[:400])
    (tmp_path / "f.txt.validator").write_text('"v1"')
    assert rebuild.download("https://x.test/f", dest, transport=_server(ranges), log=lambda _: None) == "resumed"
    assert ranges == ["bytes=400-"]
    assert dest.read_bytes() == BODY
    assert not (tmp_path / "f.txt.validator").exists()


def test_a_partial_of_an_older_file_is_not_joined_to_the_new_one(tmp_path):
    """A "-latest" URL points at a new file every day."""
    dest, ranges = tmp_path / "f.txt", []
    dest.write_bytes(b"X" * 400)  # from yesterday's file
    (tmp_path / "f.txt.validator").write_text('"v0"')
    rebuild.download("https://x.test/f", dest, transport=_server(ranges, etag='"v1"'), log=lambda _: None)
    assert dest.read_bytes() == BODY


def test_a_finished_file_is_kept_when_the_server_copy_changes(tmp_path):
    """The city rewrites its YTD extract every day; a finished download (no
    .validator left) is kept rather than fetched again."""
    dest, ranges, lines = tmp_path / "f.txt", [], []
    dest.write_bytes(b"X" * 900)
    assert rebuild.download("https://x.test/f", dest, transport=_server(ranges), log=lines.append) == "skipped"
    assert ranges == [] and "delete to refresh" in lines[0]


def test_download_retries_after_a_connection_reset(tmp_path):
    dest, ranges, calls = tmp_path / "f.txt", [], {"n": 0}
    inner = _server(ranges)

    def flaky(request):
        if request.method == "GET" and calls["n"] == 0:
            calls["n"] += 1
            dest.write_bytes(BODY[:300])  # what arrived before the reset
            raise httpx.ReadError("Connection reset by peer")
        return inner.handle_request(request)

    status = rebuild.download("https://x.test/f", dest, transport=httpx.MockTransport(flaky), log=lambda _: None)
    assert status == "downloaded"
    assert ranges == ["bytes=300-"]
    assert dest.read_bytes() == BODY


def test_usdm_class_needs_half_the_county():
    assert usdm.class_from_area_percent({"none": 100, "d0": 0, "d1": 0, "d2": 0, "d3": 0, "d4": 0}) is None
    assert usdm.class_from_area_percent({"none": 60, "d0": 40}) is None
    assert usdm.class_from_area_percent({"none": 40, "d0": 30, "d1": 30}) == "D0"
    assert usdm.class_from_area_percent({"d1": 30, "d2": 25}) == "D1"  # D2+ is 25%, D1+ is 55%
    assert usdm.class_from_area_percent({"d4": 80}) == "D4"


def test_county_weeks_map_each_day_to_its_week():
    rows = [
        {"validStart": "2026-07-14T00:00:00", "validEnd": "2026-07-20T23:59:59", "none": 0, "d0": 100},
        {"validStart": "2026-07-07T00:00:00", "validEnd": "2026-07-13T23:59:59", "none": 100},
    ]
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, json=rows)

    weeks = usdm.county_weekly_classes("48201", date(2026, 7, 1), date(2026, 7, 20), transport=httpx.MockTransport(handler))
    assert seen["aoi"] == "48201" and seen["startdate"] == "7/1/2026"
    assert usdm.class_on(weeks, date(2026, 7, 10)) is None
    assert usdm.class_on(weeks, date(2026, 7, 15)) == "D0"
    assert usdm.class_on(weeks, date(2026, 8, 1)) is None


def test_current_class_takes_the_worst_nested_polygon():
    def handler(request):
        assert "US_Drought_Intensity_v1" in str(request.url)
        return httpx.Response(200, json={"features": [{"attributes": {"dm": 0}}, {"attributes": {"dm": 2}}]})

    assert usdm.current_usdm_class(29.76, -95.41, transport=httpx.MockTransport(handler)) == "D2"
    empty = httpx.MockTransport(lambda r: httpx.Response(200, json={"features": []}))
    assert usdm.current_usdm_class(29.76, -95.41, transport=empty) is None


def test_current_class_raises_on_an_arcgis_error_body():
    """ArcGIS answers errors with HTTP 200: the old URL's failure looked like
    'no drought' until this check."""
    bad = httpx.MockTransport(lambda r: httpx.Response(200, json={"error": {"code": 400, "message": "Invalid URL"}}))
    try:
        usdm.current_usdm_class(29.76, -95.41, transport=bad)
    except httpx.HTTPError as e:
        assert "Invalid URL" in str(e)
    else:
        raise AssertionError("an ArcGIS error body must not read as 'no drought'")


def test_row_counts(db):
    dal.upsert_segment_stubs_bulk(db, [(1, "A", "residential", 29.7, -95.4), (2, "B", "residential", 29.8, -95.4)])
    dal.upsert_complaints_bulk(db, [
        ("C1", 1, "Water Leak", "t", "Routed", 29.7, -95.4, "2026-07-01 10:00:00", None),
        ("C2", None, "Water Leak", "t", "Routed", 29.7, -95.4, "2026-07-02 10:00:00", None),
    ])
    dal.upsert_moisture_day(db, "2026-07-01", "S", 0.0, 30.0, 1, 2, 3, "stable", "D0", region_key="S")
    dal.upsert_moisture_day(db, "2026-07-02", "S", 0.0, 30.0, 1, 2, 3, "stable", None, region_key="S")
    db.commit()

    counts = dal.data_row_counts(db)
    assert counts == {
        "complaints": 2, "complaints_on_a_segment": 1, "street_segments": 2, "segments_profiled": 0,
        "moisture_days": 2, "moisture_days_with_usdm": 1,
    }


def test_moisture_sync_gives_each_past_day_its_own_week(database_url, db, monkeypatch):
    from pluvial.ingest import moisture_sync, ncei

    monkeypatch.setattr(ncei, "fetch_daily", lambda start, end, station: [
        {"DATE": "2026-07-10", "PRCP": "0", "TMAX": "33"},
        {"DATE": "2026-07-15", "PRCP": "0", "TMAX": "34"},
    ])
    monkeypatch.setattr(usdm, "county_weekly_classes", lambda fips, start, end: [
        (date(2026, 7, 7), date(2026, 7, 13), None),
        (date(2026, 7, 14), date(2026, 7, 20), "D1"),
    ])
    monkeypatch.setattr(usdm, "current_usdm_class", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no point query")))

    moisture_sync.sync(30, station="S", usdm_fips="48201", init=False)

    rows = db.execute("SELECT date, usdm_class FROM moisture_history ORDER BY date").fetchall()
    assert [(str(r["date"]), r["usdm_class"]) for r in rows] == [("2026-07-10", None), ("2026-07-15", "D1")]


def test_311_times_are_stored_as_houston_time_whatever_the_machine_zone(db):
    """Regression: the extract's times have no offset, and Postgres used to
    read them in the session's zone (the owner's Mac: Asia/Kolkata), putting
    every complaint 10.5 to 11.5 hours off."""
    import duckdb

    from pluvial.ingest.houston_311 import houston_date

    duck = duckdb.connect()
    duck.execute("""CREATE TABLE complaints AS SELECT * FROM (VALUES
        ('S1', 1, 'Water Leak', 't', 'Routed', 29.7, -95.4,
         TIMESTAMP '2026-07-01 10:00:00', NULL::TIMESTAMP),
        ('W1', 1, 'Water Leak', 't', 'Routed', 29.7, -95.4,
         TIMESTAMP '2026-01-10 22:30:00', TIMESTAMP '2026-01-11 08:00:00')
    ) t(case_number, segment_id, incident_case_type, title, status, latitude, longitude, created_at, closed_at)""")
    rows = rebuild.complaint_rows(duck)

    db.execute("SET TIME ZONE 'Asia/Kolkata'")
    dal.upsert_segment_stubs_bulk(db, [(1, "A", "residential", 29.7, -95.4)])
    dal.upsert_complaints_bulk(db, rows)
    utc = {
        r["case_number"]: r["t"]
        for r in db.execute(
            "SELECT case_number, to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS t FROM complaints"
        )
    }
    assert utc == {"S1": "2026-07-01 15:00", "W1": "2026-01-11 04:30"}  # CDT is UTC-5, CST is UTC-6

    created = db.execute("SELECT created_at FROM complaints WHERE case_number = 'W1'").fetchone()["created_at"]
    assert houston_date(created) == "2026-01-10"  # evening in Houston, already the 11th in UTC and India
