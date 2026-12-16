"""Saved runs, read-only: the list and one run's events for the replay
player. They read Postgres only: no Mireye, no model, no network."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from pluvial import saved_runs
from pluvial.memory import dal

router = APIRouter()


@router.get("/runs")
def list_runs() -> list[dict[str, Any]]:
    """The 100 newest saved runs, newest first, without their events."""
    with dal.connect(autocommit=True) as con:
        return saved_runs.list_runs(con)


@router.get("/runs/{run_id:int}")
def get_run(run_id: int) -> dict[str, Any]:
    """One saved run: its plan and every event with its time offset. The
    frontend's "Export" button saves this same JSON to a file."""
    with dal.connect(autocommit=True) as con:
        run = saved_runs.get_run(con, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="saved run not found")
    return run
