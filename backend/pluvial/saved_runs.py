"""Saved runs: record every live run's event stream and read it back.

`record()` wraps the SSE generator of a live run. It passes every frame to
the browser unchanged and keeps a copy with its time offset. When the
stream ends for any reason (done, error, or the browser left), the run is
written to `saved_runs`, so a demo can replay it later with no network and
no keys. The replay itself happens in the browser: it feeds these events to
the same reducer the live screen uses.

The rows live in this module, not in `memory/dal.py`: nothing else reads
them, and keeping them apart keeps the shared data layer small.
"""
from __future__ import annotations

import json
import time
from contextlib import aclosing
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, Literal, Optional

import psycopg
from psycopg.types.json import Jsonb

from pluvial.memory import dal

_LIST_COLUMNS = (
    "run_id, location_id, label, query_text, model, started_at, duration_ms, "
    "status, lookups_spent, jsonb_array_length(events_json) AS n_events"
)


def _event_of(frame: str) -> Optional[dict[str, Any]]:
    for line in frame.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:])
    return None


RunStatus = Literal["done", "error", "incomplete"]


def _status(events: list[dict[str, Any]]) -> RunStatus:
    """A saved run's end state, from the events it sent:

        error       an error event was sent
        done        the last event is `done` (the rulings were recorded),
                    even if the browser left right after it
        incomplete  the stream stopped before `done` or `error`
                    (the browser left, or the server stopped)
    """
    if any(e["event"]["type"] == "error" for e in events):
        return "error"
    if events and events[-1]["event"]["type"] == "done":
        return "done"
    return "incomplete"


async def record(
    frames: AsyncIterator[str],
    *,
    model: str,
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[str]:
    """Yield each frame unchanged and save the run when the stream ends.

    A run that stopped before its `location` event (no Mireye account, a
    failed model check) put nothing on the screen, so it is not saved.
    """
    started_at = datetime.now(timezone.utc)
    t0 = clock()
    events: list[dict[str, Any]] = []
    try:
        async with aclosing(frames) as inner:
            async for frame in inner:
                event = _event_of(frame)
                if event is not None:
                    events.append({"t_ms": round((clock() - t0) * 1000), "event": event})
                yield frame
    finally:
        location = next((e["event"]["payload"] for e in events if e["event"]["type"] == "location"), None)
        if location is not None:
            with dal.connect() as con:
                save_run(con, location=location, model=model, started_at=started_at,
                         status=_status(events), events=events)


def save_plan(con: psycopg.Connection, plan: dict[str, Any]) -> None:
    con.execute(
        """
        INSERT INTO location_plans (location_id, plan_json, planned_at) VALUES (%s, %s, %s)
        ON CONFLICT (location_id) DO UPDATE SET plan_json = EXCLUDED.plan_json,
                                                planned_at = EXCLUDED.planned_at
        """,
        (plan["location_id"], Jsonb(plan), datetime.now(timezone.utc)),
    )


def save_run(
    con: psycopg.Connection, *, location: dict[str, Any], model: str,
    started_at: datetime, status: str, events: list[dict[str, Any]],
) -> int:
    location_id = int(location["location_id"])
    plan = con.execute(
        "SELECT plan_json FROM location_plans WHERE location_id = %s", (location_id,)
    ).fetchone()
    cur = con.execute(
        """
        INSERT INTO saved_runs (location_id, label, query_text, model, started_at, duration_ms,
                                status, lookups_spent, plan_json, events_json)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING run_id
        """,
        (
            location_id, location.get("label") or "", location.get("query_text") or "", model,
            started_at, events[-1]["t_ms"] if events else 0, status,
            events[-1]["event"].get("lookups_spent", 0) if events else 0,
            Jsonb(plan["plan_json"]) if plan else None, Jsonb(events),
        ),
    )
    return cur.fetchone()["run_id"]


def list_runs(con: psycopg.Connection, limit: int = 100) -> list[dict[str, Any]]:
    rows = con.execute(
        f"SELECT {_LIST_COLUMNS} FROM saved_runs ORDER BY run_id DESC LIMIT %s", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_run(con: psycopg.Connection, run_id: int) -> Optional[dict[str, Any]]:
    row = con.execute(
        f"SELECT {_LIST_COLUMNS}, plan_json AS plan, events_json AS events "
        "FROM saved_runs WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    return dict(row) if row else None
