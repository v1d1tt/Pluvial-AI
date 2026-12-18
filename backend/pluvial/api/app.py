"""FastAPI app for Pluvial-AI: it only puts the routers together.

    analyze_routes  address mode: plan, run (the only path that fetches),
                    one stored analysis
    chat_routes     chat turns and confirmed quotes
    runs_routes     saved runs, read-only, for the replay player
    houston_routes  the Houston evaluation surface: board, segments,
                    verdicts, street lookup, stats

`POST /cascade/run` used to live here and is deliberately gone. It pinned
the Mireye wrapper at ceiling=0, so the flagship "prove it's real" path
never called Mireye; it re-reasoned over a profile fetched months earlier.
`POST /analyze/plan` + `POST /analyze/run` replace it and fetch live ground
for whatever address is typed.

The app runs only on the owner's Mac: uvicorn binds to 127.0.0.1 and CORS
allows only the local frontend.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

from pluvial import llm  # noqa: E402
from pluvial.api.analyze_routes import router as analyze_router  # noqa: E402
from pluvial.api.chat_routes import router as chat_router  # noqa: E402
from pluvial.api.houston_routes import router as houston_router  # noqa: E402
from pluvial.api.runs_routes import router as runs_router  # noqa: E402
from pluvial.memory import dal  # noqa: E402
from pluvial.mireye.lookups import LookupLedger  # noqa: E402

FRONTEND_ORIGIN = "http://localhost:3000"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    dal.init_db()
    try:
        llm.configure()
    except llm.LLMNotConfigured as e:
        # The Houston board and saved data still work without a model key;
        # a live run reports this through its model check.
        print(f"[llm] {e}; live runs will refuse until it is set", flush=True)
    yield


app = FastAPI(title="Pluvial-AI API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_ORIGIN],
    allow_methods=["GET", "POST"],
    allow_headers=["content-type"],
)


app.include_router(analyze_router)
app.include_router(chat_router)
app.include_router(runs_router)
app.include_router(houston_router)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/lookups")
def lookups():
    """This month's Mireye lookup count: used, limit, left."""
    return LookupLedger().summary()
