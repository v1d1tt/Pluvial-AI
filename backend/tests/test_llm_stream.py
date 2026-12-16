"""Gemini streams parallel tool calls without `index`. The Agents SDK keys
streamed tool calls by index, so without the fix in pluvial.llm three calls
merge into one with arguments like '{"sample_id":1}{}{}' (seen live on
2026-12-16, then Gemini refused the next request with 400)."""
from __future__ import annotations

import asyncio
import json

import httpx

from pluvial.llm import ToolCallIndexTransport


def _chunk(name: str, args: str, call_id: str) -> str:
    delta = {"role": "assistant", "tool_calls": [
        {"function": {"name": name, "arguments": args}, "id": call_id, "type": "function"}]}
    return "data: " + json.dumps({"choices": [{"delta": delta, "index": 0}], "object": "chat.completion.chunk"})


class _Fixed(httpx.AsyncBaseTransport):
    def __init__(self, body: str):
        self.body = body

    async def handle_async_request(self, request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=self.body.encode())


def test_parallel_tool_calls_without_index_get_their_own_index():
    body = "\n\n".join([
        _chunk("usgs_gage", '{"sample_id":1}', "call_a"),
        _chunk("moisture_history", "{}", "call_b"),
        _chunk("consequence_surface", "{}", "call_c"),
        "data: [DONE]",
    ]) + "\n\n"

    async def run():
        async with httpx.AsyncClient(transport=ToolCallIndexTransport(_Fixed(body))) as client:
            return (await client.post("https://x/v1beta/openai/chat/completions", json={})).text

    events = [json.loads(line[6:]) for line in asyncio.run(run()).splitlines()
              if line.startswith("data: {")]
    calls = [e["choices"][0]["delta"]["tool_calls"][0] for e in events]
    assert [(c["index"], c["id"], c["function"]["name"]) for c in calls] == [
        (0, "call_a", "usgs_gage"), (1, "call_b", "moisture_history"), (2, "call_c", "consequence_surface")]


def test_a_stream_that_has_indexes_is_left_alone():
    chunk = json.loads(_chunk("double", '{"n":', "call_a")[6:])
    chunk["choices"][0]["delta"]["tool_calls"][0]["index"] = 0
    more = {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "21}"}}]}, "index": 0}]}
    body = f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(more)}\n\n"

    async def run():
        async with httpx.AsyncClient(transport=ToolCallIndexTransport(_Fixed(body))) as client:
            return (await client.post("https://x/c", json={})).text

    assert asyncio.run(run()) == body


# --- Free-tier rate limits (Gemini, seen live 2026-12-16) -------------------

from pluvial.llm import RateLimitRetryTransport  # noqa: E402


def _quota_429(quota_id: str, delay: str) -> httpx.Response:
    return httpx.Response(429, json=[{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}}])


class _Script(httpx.AsyncBaseTransport):
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), 0

    async def handle_async_request(self, request):
        self.calls += 1
        return self.responses.pop(0)


def _post(transport) -> httpx.Response:
    async def run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await client.post("https://x/c", json={"model": "m"})
    return asyncio.run(run())


def test_a_per_minute_limit_waits_the_given_delay_and_retries():
    waits: list[float] = []
    inner = _Script(_quota_429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "15s"),
                    httpx.Response(503, text="overloaded"), httpx.Response(200, json={"ok": 1}))
    response = _post(RateLimitRetryTransport(inner, sleep=_record(waits)))
    assert response.status_code == 200 and inner.calls == 3
    assert waits[0] == 16  # 15 s from Gemini, plus 1


def test_a_per_day_limit_is_returned_at_once():
    waits: list[float] = []
    inner = _Script(_quota_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "28905s"))
    response = _post(RateLimitRetryTransport(inner, sleep=_record(waits)))
    assert response.status_code == 429 and inner.calls == 1 and waits == []


def _record(waits):
    async def sleep(seconds):
        waits.append(seconds)
    return sleep


def test_a_stream_cut_by_an_error_inside_it_is_sent_again():
    """Seen live: HTTP 200, one chunk, then a 503 error body inside the stream."""
    cut = 'data: {"choices":[{"delta":{"content":"{\\"claims\\": ["},"index":0}]}\n\n[{"error": {"code": 503}}]\n'
    good = 'data: {"choices":[{"delta":{"content":"{}"},"finish_reason":"stop","index":0}]}\n\ndata: [DONE]\n\n'
    sse = {"content-type": "text/event-stream"}
    waits: list[float] = []
    inner = _Script(httpx.Response(200, headers=sse, content=cut.encode()),
                    httpx.Response(200, headers=sse, content=good.encode()))
    response = _post(RateLimitRetryTransport(inner, sleep=_record(waits)))
    assert inner.calls == 2 and response.text == good and len(waits) == 1
