"""FastAPI app for Pluvial-AI: it only puts the routers together.

    analyze_routes  address mode: plan, run (the only path that fetches),
                    one stored analysis
    chat_routes     chat turns and confirmed quotes
    runs_routes     saved runs, read-only, for the replay player
    houston_routes  the Houston evaluation surface: board, segments,
                    verdicts, street lookup, stats

The app runs only on the owner's Mac: uvicorn binds to 127.0.0.1 and CORS
allows only the local frontend.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from pluvial import llm
from pluvial.api.analyze_routes import router as analyze_router
from pluvial.api.chat_routes import router as chat_router
from pluvial.api.houston_routes import router as houston_router
from pluvial.api.runs_routes import router as runs_router
from pluvial.memory import dal
from pluvial.mireye.lookups import LookupLedger

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

FRONTEND_ORIGIN = "http://localhost:3000"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # The keys are read when the server starts, not when this module is
    # imported: a test that imports the app never sees backend/.env.
    load_dotenv(ENV_FILE)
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
# DNS rebinding: a page on evil.example whose name now points at 127.0.0.1
# would be same-origin with the API. Only local host names are served.
# ("testserver" is the name FastAPI's TestClient sends.)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.middleware("http")
async def refuse_cross_site_posts(request: Request, call_next):
    """CORS only hides answers; it does not stop a request. A page on any
    other site can still send a "simple" POST (no preflight) to
    /analyze/run or /chat/confirm and spend lookups. A browser always sends
    Origin on such a request, so any POST whose Origin is not the local
    frontend is refused before a route runs. A request with no Origin (curl,
    the CLI, the Next.js server) is not from a web page and is let in."""
    origin = request.headers.get("origin")
    if request.method == "POST" and origin is not None and origin != FRONTEND_ORIGIN:
        return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
    return await call_next(request)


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
