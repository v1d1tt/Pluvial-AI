"""US Drought Monitor: the coarse weekly corroborator for the Movement
Trigger State (design spec §4.2).

Two sources, both free and keyless:

- current_usdm_class(lat, lon): the current map, as a point query on Esri's
  Living Atlas layer. The old `USDM_current` service now answers 400
  "Invalid URL" (checked 2026-12-16); `US_Drought_Intensity_v1` layer 3 is
  its replacement. D-level polygons nest (a D2 area is also inside D1 and
  D0), so a point can hit several: the worst one counts. No polygon means
  no drought, which is better than D0.
- county_weekly_classes(fips, start, end): the past weeks for one county,
  from the USDM's own data service. The backtest needs the class as it was
  on the day of each complaint, not today's map.
"""
from __future__ import annotations

from datetime import date

import httpx

USDM_URL = (
    "https://services9.arcgis.com/RHVPKKiFTONKtxq3/ArcGIS/rest/services/"
    "US_Drought_Intensity_v1/FeatureServer/3/query"
)
USDM_COUNTY_URL = (
    "https://usdmdataservices.unl.edu/api/CountyStatistics/GetDroughtSeverityStatisticsByAreaPercent"
)

HOUSTON_REPRESENTATIVE_POINT = (29.76, -95.41)  # metro centroid; polygons don't vary within the metro
HARRIS_COUNTY_FIPS = "48201"


def current_usdm_class(
    lat: float = HOUSTON_REPRESENTATIVE_POINT[0],
    lon: float = HOUSTON_REPRESENTATIVE_POINT[1],
    transport: httpx.BaseTransport | None = None,
) -> str | None:
    with httpx.Client(timeout=30, transport=transport) as client:
        r = client.get(
            USDM_URL,
            params={
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "inSR": 4326,
                "spatialRel": "esriSpatialRelIntersects",
                "outFields": "dm",
                "returnGeometry": "false",
                "f": "json",
            },
        )
        r.raise_for_status()
        body = r.json()
    if "error" in body:  # ArcGIS reports errors in a 200 body
        raise httpx.HTTPError(f"USDM query failed: {body['error']}")
    levels = [f["attributes"].get("dm") for f in body.get("features", [])]
    levels = [lvl for lvl in levels if lvl is not None]
    return f"D{max(levels)}" if levels else None


def class_from_area_percent(row: dict) -> str | None:
    """The worst D level that covers at least half the county.

    The service gives the share of the county in each category (none, d0 to
    d4, summing to 100). Half the area is the rule because one dry corner
    of a big county says little about the city in it."""
    cumulative = 0.0
    for level in (4, 3, 2, 1, 0):
        cumulative += float(row.get(f"d{level}") or 0)
        if cumulative >= 50.0:
            return f"D{level}"
    return None


def county_weekly_classes(
    fips: str, start: date, end: date, transport: httpx.BaseTransport | None = None,
) -> list[tuple[date, date, str | None]]:
    """(valid_start, valid_end, class) for every USDM week in [start, end]."""
    with httpx.Client(timeout=30, transport=transport) as client:
        r = client.get(
            USDM_COUNTY_URL,
            params={
                "aoi": fips,
                "startdate": f"{start.month}/{start.day}/{start.year}",
                "enddate": f"{end.month}/{end.day}/{end.year}",
                "statisticsType": 1,
            },
            headers={"Accept": "application/json"},
        )
        r.raise_for_status()
        rows = r.json()
    weeks = [
        (
            date.fromisoformat(row["validStart"][:10]),
            date.fromisoformat(row["validEnd"][:10]),
            class_from_area_percent(row),
        )
        for row in rows
    ]
    return sorted(weeks)


def class_on(weeks: list[tuple[date, date, str | None]], day: date) -> str | None:
    for start, end, cls in weeks:
        if start <= day <= end:
            return cls
    return None
