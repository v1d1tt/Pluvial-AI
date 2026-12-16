"""Which model answers, and through which endpoint.

Every agent in the app gets its model name from here, and every request goes
through one `AsyncOpenAI` client in Chat Completions mode. The endpoint is
any OpenAI-compatible one; the default is Google AI Studio's, so the app
runs on the Gemini free tier.

Settings (in `backend/.env`):

    LLM_BASE_URL        OpenAI-compatible base URL (default: Google AI Studio)
    LLM_API_KEY         the key for that endpoint
    LLM_MODEL_TRIAGE    model for Triage and the region-query parser
    LLM_MODEL_REASONING model for Investigator, Skeptic and Adjudicator
    LLM_MODEL_ORCHESTRATOR model for the chat orchestrator

Tracing is off: the SDK would otherwise try to upload traces to OpenAI with
a key that is not an OpenAI key.

Record and replay (for CI, which has no key):

    LLM_RECORD_DIR  save every reply as <sha256 of method, path and body>.json
    LLM_REPLAY_DIR  answer every request from those files; a request with no
                    saved reply fails, so a changed prompt cannot pass quietly

Only the request body is hashed and only the response body is saved:
headers, and so the key, are never written.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Literal

import httpx
from openai import AsyncOpenAI
from pydantic import BaseModel

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# Probed on 2026-12-16 on the free tier. Flash models allow 20 requests a
# day each (gemini-3.6-flash, gemini-3-flash, seen in 429 answers) and one
# address run makes 14-30, so they cannot finish one run a day. Flash-Lite
# ran the whole flow in 33 s. gemini-3.8-flash: 43 s per turn, then a
# timeout. gemini-2.5-flash: closed to new keys. Set LLM_MODEL_* to use a
# stronger model with a paid key.
DEFAULT_MODELS: dict[str, str] = {
    "triage": "gemini-3.5-flash-lite",
    "reasoning": "gemini-3.5-flash-lite",
    "orchestrator": "gemini-3.5-flash-lite",
}
REQUEST_TIMEOUT_S = 120.0

Role = Literal["triage", "reasoning", "orchestrator"]

_ROLE_ENV: dict[Role, str] = {
    "triage": "LLM_MODEL_TRIAGE",
    "reasoning": "LLM_MODEL_REASONING",
    "orchestrator": "LLM_MODEL_ORCHESTRATOR",
}


class LLMNotConfigured(RuntimeError):
    pass


def model_for(role: Role) -> str:
    return os.environ.get(_ROLE_ENV[role]) or DEFAULT_MODELS[role]


def base_url() -> str:
    return os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL


def request_hash(request: httpx.Request) -> str:
    body = json.loads(request.content or b"{}")
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    path = request.url.path.rsplit("/", 1)[-1]   # "completions": the base URL may differ
    return hashlib.sha256(f"{request.method} {path} {canonical}".encode()).hexdigest()[:24]


class RecordingTransport(httpx.AsyncBaseTransport):
    def __init__(self, directory: Path, inner: httpx.AsyncBaseTransport | None = None):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.inner = inner or httpx.AsyncHTTPTransport(retries=0)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        body = await response.aread()
        if response.status_code == 200:
            (self.directory / f"{request_hash(request)}.json").write_bytes(body)
        # The body is already decoded, so drop the headers that describe the wire form.
        headers = {k: v for k, v in response.headers.items()
                   if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}
        return httpx.Response(response.status_code, headers=headers, content=body, request=request)


class ReplayTransport(httpx.AsyncBaseTransport):
    def __init__(self, directory: Path):
        self.directory = directory

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        path = self.directory / f"{request_hash(request)}.json"
        if not path.exists():
            return httpx.Response(
                404, json={"error": {"message": f"no recorded reply {path.name}; record again"}}, request=request,
            )
        body = path.read_bytes()
        kind = "text/event-stream" if body.startswith(b"data:") else "application/json"
        return httpx.Response(
            200, content=body, headers={"content-type": kind}, request=request,
        )


class _IndexedToolCalls:
    """Rewrites one SSE stream, line by line. Gemini's OpenAI-compatible
    endpoint streams each parallel tool call as its own chunk with no
    `index`. The Agents SDK keys streamed calls by index, so it merges them
    into one call (seen live: arguments '{"sample_id":1}{}{}'). This gives
    each new call id the next index. A stream that has indexes is unchanged."""

    def __init__(self):
        self.by_id: dict[str, int] = {}
        self.last: int | None = None

    def line(self, raw: str) -> str:
        if not raw.startswith("data: {") or '"tool_calls"' not in raw:
            return raw
        chunk = json.loads(raw[6:])
        changed = False
        for choice in chunk.get("choices") or []:
            for call in (choice.get("delta") or {}).get("tool_calls") or []:
                if call.get("index") is not None:
                    continue
                call_id = call.get("id")
                if call_id is not None and call_id not in self.by_id:
                    self.by_id[call_id] = len(self.by_id)
                index = self.by_id[call_id] if call_id is not None else self.last
                call["index"] = 0 if index is None else index
                self.last = call["index"]
                changed = True
        return "data: " + json.dumps(chunk) if changed else raw


class _RewrittenStream(httpx.AsyncByteStream):
    def __init__(self, inner: httpx.AsyncByteStream):
        self.inner = inner
        self.fix = _IndexedToolCalls()

    async def __aiter__(self):
        pending = ""
        async for part in self.inner:
            pending += part.decode()
            *lines, pending = pending.split("\n")
            if lines:
                yield ("\n".join(self.fix.line(x) for x in lines) + "\n").encode()
        if pending:
            yield self.fix.line(pending).encode()

    async def aclose(self):
        await self.inner.aclose()


class ToolCallIndexTransport(httpx.AsyncBaseTransport):
    """Wraps every model transport (live, record, replay); see _IndexedToolCalls."""

    def __init__(self, inner: httpx.AsyncBaseTransport):
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["accept-encoding"] = "identity"  # the stream is rewritten as text
        response = await self.inner.handle_async_request(request)
        if "text/event-stream" not in response.headers.get("content-type", ""):
            return response
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        return httpx.Response(response.status_code, headers=headers,
                              stream=_RewrittenStream(response.stream), request=request)


class RateLimitRetryTransport(httpx.AsyncBaseTransport):
    """Waits out short free-tier limits. The Gemini free tier allows a few
    requests a minute per model, and the three cascades run in parallel, so
    a run passes it every time. A per-minute 429 carries a RetryInfo delay
    (15-37 s seen); wait that long and send again. A 503 gets a short
    back-off. A delay over MAX_WAIT_S is returned at once: that is a per-day
    limit (Gemini gives hours), and the run should fail with its message."""

    MAX_TRIES = 8
    MAX_WAIT_S = 90.0

    def __init__(self, inner: httpx.AsyncBaseTransport, sleep=None):
        self.inner = inner
        self.sleep = sleep or asyncio.sleep

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        for attempt in range(1, self.MAX_TRIES + 1):
            response = await self._complete(await self.inner.handle_async_request(request), request)
            wait = await self._wait_before_retry(response, attempt)
            if wait is None or attempt == self.MAX_TRIES:
                return response
            await response.aclose()
            await self.sleep(wait)
        return response  # not reached

    @staticmethod
    async def _complete(response: httpx.Response, request: httpx.Request) -> httpx.Response:
        """Read a 200 stream to the end. Gemini sometimes sends a few chunks
        and then an error body inside the stream (seen: 503 "high demand");
        the SDK would take the half answer as final. Such a stream becomes a
        503 here, so it is sent again. The app shows tool calls only, never
        text deltas, so reading the whole stream first costs nothing."""
        if response.status_code != 200 or "text/event-stream" not in response.headers.get("content-type", ""):
            return response
        body = await response.aread()
        text = body.decode(errors="replace")
        broken = "data: [DONE]" not in text or any(
            line.strip() and not line.startswith("data:") for line in text.splitlines())
        headers = {k: v for k, v in response.headers.items()
                   if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}
        return httpx.Response(503 if broken else 200, headers=headers, content=body, request=request)

    async def _wait_before_retry(self, response: httpx.Response, attempt: int) -> float | None:
        if response.status_code == 503:
            return min(2.0 ** attempt, 30.0)
        if response.status_code != 429:
            return None
        await response.aread()
        try:
            body = response.json()
            error = (body[0] if isinstance(body, list) else body)["error"]
        except (ValueError, KeyError, IndexError, TypeError):
            return None
        details = error.get("details") or []
        delays = [d["retryDelay"] for d in details if "retryDelay" in d]
        try:
            wait = float(delays[0].rstrip("s")) + 1 if delays else 2.0 ** attempt
        except ValueError:
            wait = 2.0 ** attempt
        return wait if wait <= self.MAX_WAIT_S else None


def _http_client() -> httpx.AsyncClient:
    if os.environ.get("LLM_REPLAY_DIR"):
        inner: httpx.AsyncBaseTransport = ReplayTransport(Path(os.environ["LLM_REPLAY_DIR"]))
    elif os.environ.get("LLM_RECORD_DIR"):
        inner = RecordingTransport(Path(os.environ["LLM_RECORD_DIR"]))
    else:
        inner = httpx.AsyncHTTPTransport(retries=0)
    if not os.environ.get("LLM_REPLAY_DIR"):
        inner = RateLimitRetryTransport(inner)
    return httpx.AsyncClient(transport=ToolCallIndexTransport(inner), timeout=REQUEST_TIMEOUT_S)


_configured = False


def configure() -> None:
    """Point the Agents SDK at the configured endpoint. Safe to call more
    than once. Raises if no key is set, so a run fails before it starts
    instead of halfway through the first agent."""
    global _configured
    from agents import set_default_openai_api, set_default_openai_client, set_tracing_disabled

    key = os.environ.get("LLM_API_KEY")
    if os.environ.get("LLM_REPLAY_DIR"):
        key = "replay"   # nothing leaves the machine
    if not key:
        raise LLMNotConfigured("LLM_API_KEY is not set in backend/.env")
    set_tracing_disabled(True)
    set_default_openai_api("chat_completions")
    # 120 s per request: the free tier is sometimes slow (89 s was seen for a
    # one-word reply), but a run must fail with a message, not hang.
    client = AsyncOpenAI(base_url=base_url(), api_key=key, http_client=_http_client(), timeout=REQUEST_TIMEOUT_S,
                         max_retries=0)  # RateLimitRetryTransport is the one retry rule
    set_default_openai_client(client, use_for_tracing=False)
    _configured = True


def is_configured() -> bool:
    return _configured


class ModelCheckAnswer(BaseModel):
    city: str
    doubled: int


async def model_check(role: Role = "reasoning") -> dict[str, object]:
    """Checks the model on the same path the cascades use: a streamed run,
    two tool calls in one turn, then a typed answer. (A one-tool,
    non-streamed check once passed while every streamed run failed: Gemini
    streams parallel tool calls without `index`.) Returns {"ok", "model",
    "detail"} and never raises, so the caller can print a plain line."""
    from agents import Agent, Runner, function_tool

    calls: list[str] = []

    @function_tool
    def double(n: int) -> int:
        """Return n times two."""
        calls.append(f"double({n})")
        return n * 2

    @function_tool
    def city() -> str:
        """Return the name of the city to report."""
        calls.append("city()")
        return "Houston"

    model = model_for(role)
    try:
        configure()
        agent = Agent(
            name="ModelCheck",
            instructions=("In your first turn, call both tools together: double with n=21, and city. "
                          "Call each tool once only. Then answer with city=the city tool's result and "
                          "doubled=the double tool's result."),
            model=model,
            tools=[double, city],
            output_type=ModelCheckAnswer,
        )
        result = Runner.run_streamed(agent, "Run the check.", max_turns=4)
        async for _ in result.stream_events():
            pass
        answer: ModelCheckAnswer = result.final_output
    except Exception as e:  # any provider or parsing failure is a failed check
        return {"ok": False, "model": model, "detail": f"{type(e).__name__}: {e}"[:300]}
    if sorted(set(calls)) != ["city()", "double(21)"]:
        return {"ok": False, "model": model, "detail": f"tool calls were {calls}, expected double(21) and city()"}
    if (answer.city, answer.doubled) != ("Houston", 42):
        return {"ok": False, "model": model, "detail": f"typed answer was wrong: {answer.model_dump()}"}
    return {"ok": True, "model": model, "detail": "streamed tool calls and typed answer work"}
