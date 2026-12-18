"""Address mode's HTTP surface: plan, run, and chat.

Split into its own router rather than piled into `app.py`, which is already
the Houston evaluation surface (queue, segments, verdicts, stats). The two
sets of endpoints answer to different products and it should be obvious
from the file list which is which.

The split between `/analyze/plan` and `POST /analyze/run` is the lookup
gate, and it is structural rather than advisory: `plan` has no code path
that can fetch, and `run` cannot be reached without a `location_id` that
only `plan` mints. Nothing uses a Mireye lookup that a person did not click
for. There is no GET route that fetches: a GET can be fired by a link, a
prefetch or an <img> tag.
"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from pluvial import analyze, llm, saved_runs
from pluvial.agents.address_stream import merge_to_queue, stream_all_threats
from pluvial.agents.context import AddressContext
from pluvial.api.events import EventStream
from pluvial.memory import dal
from pluvial.mireye.accounts import MireyeClientPool, NoMireyeAccountConfigured
from pluvial.mireye.wrapper import MireyeToolWrapper, RunBudget

router = APIRouter()

# Streaming responses must not be buffered by an intermediary, or every
# event arrives at once at the end — which would look exactly like the
# precomputed result this whole design exists to disprove.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


class PlanRequest(BaseModel):
    address: str = Field(min_length=3, max_length=200)


@router.post("/analyze/plan")
def analyze_plan(req: PlanRequest) -> dict[str, Any]:
    """Geocode, lay out the nine sample points, and count the Mireye lookups
    they need (uncached points) and how many are left this month. Uses none."""
    with dal.connect(autocommit=True) as con:
        try:
            plan = analyze.plan(con, req.address)
        except analyze.GeocodeFailed as e:
            raise HTTPException(status_code=404, detail=str(e))
        body = {**plan.as_dict(), "lookups_spent": 0}
        saved_runs.save_plan(con, body)  # a saved run replays from this plan
    return body


# Advisory-lock class for "a run of this plan is in progress" (the lookup
# ledger uses a different, single-key lock).
RUN_LOCK_CLASS = 0x52554E  # "RUN"

# One model check per server process, before the first live run: a run that
# would fail at the first agent must not use Mireye lookups first.
_model_check: dict[str, Any] | None = None


async def _ensure_model() -> dict[str, Any]:
    global _model_check
    if _model_check is None or not _model_check["ok"]:
        _model_check = await llm.model_check("reasoning")
    return _model_check


async def _analysis_events(location_id: int, run_budget_ceiling: int = 0) -> AsyncIterator[str]:
    """The whole run as SSE frames: fetch, then three concurrent cascades.

    Blocking work (the Mireye batch, the NOAA sync) is pushed to a thread so
    the event loop stays free to flush frames — otherwise the points would
    all paint at once when the batch returned, instead of the map filling in
    as results land.
    """
    stream = EventStream()

    try:
        pool = MireyeClientPool()
    except NoMireyeAccountConfigured as e:
        yield stream.make("error", {"message": str(e)}).to_sse()
        return

    check = await _ensure_model()
    if not check["ok"]:
        yield stream.make("error", {
            "message": f"model check failed for {check['model']}: {check['detail']}. "
                       "No Mireye lookup was used. Run ./demo.sh --check.",
        }).to_sse()
        return

    with dal.connect(autocommit=True) as con, pool as client:
        location = dal.get_location(con, location_id)
        if location is None:
            yield stream.make("error", {"message": f"no plan {location_id}; POST /analyze/plan first"}).to_sse()
            return

        # One run per plan at a time. Without the lock, two clicks (or two
        # tabs) both pass the phase check below before either has written a
        # point, and both spend the lookups. The lock is held by this
        # connection for the whole run and freed when it closes.
        if not con.execute("SELECT pg_try_advisory_lock(%s, %s) AS ok",
                           (RUN_LOCK_CLASS, location_id)).fetchone()["ok"]:
            yield stream.make("error", {
                "message": f"plan {location_id} is already running in another request",
            }).to_sse()
            return

        phase = dal.location_phase(con, location_id)
        if phase != "planned":
            yield stream.make("error", {
                "message": f"plan {location_id} has already been fetched ({phase}); "
                           "plan again rather than fetching the same ground twice",
            }).to_sse()
            return

        planned = dal.location_samples(con, location_id)

        yield stream.make("location", {
            "location_id": location_id,
            "label": location["label"],
            "query_text": location["query_text"],
            "lat": location["lat"],
            "lon": location["lon"],
            "region_key": location["region_key"],
        }).to_sse()
        for s in planned:
            yield stream.make("sample_planned", {
                "sample_id": s["sample_id"], "role": s["role"], "lat": s["lat"], "lon": s["lon"],
            }).to_sse()

        plan = analyze.AnalysisPlan(
            location_id=location_id, query_text=location["query_text"], label=location["label"],
            lat=location["lat"], lon=location["lon"], region_key=location["region_key"],
            station_name="", station_distance_m=0.0,
            samples=[{"sample_id": s["sample_id"], "role": s["role"], "lat": s["lat"], "lon": s["lon"]}
                     for s in planned],
            fields=[], lookups_needed=0, lookups_left=0, lookups_limit=0,
        )

        # The moisture sync is free (NOAA + USDM are keyless) and usually a
        # no-op, but the first time a region is seen it pulls 120 days from
        # NOAA and can take tens of seconds. It is announced rather than done
        # silently: the alternative is a stretch at the start of the run where
        # the map has points on it and nothing appears to be happening, which
        # is exactly the impression this design exists to avoid.
        yield stream.make("stage", {"stage": "moisture", "status": "started",
                                    "label": f"resolving regional moisture history ({location['region_key']})"}).to_sse()
        # Bounded: NOAA is free and usually quick, but it is a third-party
        # service on the critical path of a run the user has already paid
        # for. If it is slow, the analysis proceeds without it and says so —
        # the trigger state is a corroborator, not the basis of a ruling.
        try:
            synced = await asyncio.wait_for(
                asyncio.to_thread(analyze.ensure_moisture, plan), timeout=45,
            )
        except asyncio.TimeoutError:
            synced = -1
        yield stream.make("stage", {
            "stage": "moisture", "status": "finished",
            "label": (
                "moisture history unavailable — continuing without it" if synced < 0
                else f"synced {synced} days from NOAA" if synced
                else "moisture history already current"
            ),
        }).to_sse()

        yield stream.make("stage", {"stage": "fetch", "status": "started",
                                    "label": f"fetching {len(planned)} points from Mireye"}).to_sse()

        loop = asyncio.get_running_loop()
        point_queue: asyncio.Queue = asyncio.Queue()

        def on_point(record: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(point_queue.put_nowait, record)

        fetch_task = asyncio.create_task(
            asyncio.to_thread(analyze.fetch_samples, con, client, plan, on_point)
        )
        pending = len(planned)
        while pending:
            get = asyncio.create_task(point_queue.get())
            done, _ = await asyncio.wait({get, fetch_task}, return_when=asyncio.FIRST_COMPLETED)
            if get in done:
                record = get.result()
                pending -= 1
                stream.spend(0 if record["cached"] else 1)
                yield stream.make("point_profiled", {
                    "sample_id": record["sample_id"],
                    "lat": record["lat"], "lon": record["lon"],
                    "soil_usable": record["soil_usable"],
                    "profile": record["profile"],
                    "cached": record["cached"],
                    "fetched_at": record["fetched_at"],
                }).to_sse()
            elif fetch_task.done():
                get.cancel()
                failure = fetch_task.exception()
                if failure is not None:
                    # Including a refused location. The run stops here rather
                    # than arguing over ground it never read.
                    yield stream.make("error", {
                        "message": str(failure),
                        "points_fetched": len(planned) - pending,
                    }).to_sse()
                    return
                break
        await fetch_task
        yield stream.make("stage", {"stage": "fetch", "status": "finished"}).to_sse()

        samples = dal.location_samples(con, location_id)
        ctx = AddressContext(
            con=con,
            # ceiling=0: the ground was fetched before the cascade started, on
            # a plan the user confirmed. An agent mid-argument does not get
            # to fetch more.
            mireye=MireyeToolWrapper(con, client, RunBudget(ceiling=0)),
            run_budget=RunBudget(ceiling=run_budget_ceiling),
            guidance_version=dal.latest_guidance_version(con),
            location=location,
            samples=samples,
            region_key=location["region_key"],
        )

        results: dict[str, Any] = {}

        async def produce(emit) -> None:
            _, res = await stream_all_threats(ctx, stream, emit)
            results.update(res)

        try:
            async for event in merge_to_queue(produce):
                yield event.to_sse()
        except Exception as exc:
            yield stream.make("error", {"message": str(exc)}).to_sse()
            return

        from pluvial.agents.address_cascade import record_rulings

        ruling_ids = record_rulings(con, location_id, ctx.guidance_version, results)
        con.commit()
        yield stream.make("done", {
            "location_id": location_id,
            "ruling_ids": ruling_ids,
            "lookups_spent": stream.lookups_spent,
        }).to_sse()


@router.post("/analyze/run")
async def analyze_run(location_id: int) -> StreamingResponse:
    """The confirmed run: fetch the planned points (cache first) and argue
    over them. Calling this IS the confirmation; `/analyze/plan` never
    fetches, and this is the only path that does. POST only: the frontend
    reads the stream with fetch(), so it does not need EventSource's GET.
    The stream is also saved (`saved_runs.record`) for replay."""
    return StreamingResponse(
        # Every run is saved as it streams, so it can be replayed later.
        saved_runs.record(_analysis_events(location_id), model=llm.model_for("reasoning")),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/analyze/{location_id:int}")
def analysis_detail(location_id: int) -> dict[str, Any]:
    """Everything recorded about one analysed location: the samples with
    their raw field values and sources, and the rulings. This is what makes
    a result checkable after the stream has closed."""
    with dal.connect(autocommit=True) as con:
        location = dal.get_location(con, location_id)
        if location is None:
            raise HTTPException(status_code=404, detail="location not found")
        samples = dal.location_samples(con, location_id)
        rulings = dal.location_rulings(con, location_id)
        moisture = dal.current_trigger_state(con, region_key=location["region_key"])
        phase = dal.location_phase(con, location_id)
    return {"location": location, "phase": phase, "samples": samples, "rulings": rulings,
            "moisture": moisture}
