# Slice 1: run it locally at $0

## What was built

The hackathon app needed company-paid OpenAI credits, a 25,000-credit Mireye plan and a teammate's Neon database. All three are gone. This slice makes it run on one Mac at $0:

- `./demo.sh` checks the tools and keys, makes the local databases, runs a model check, starts the backend (127.0.0.1:8811) and the frontend (localhost:3000), and stops both on Ctrl+C. `--check` runs only the checks.
- The agents run on any OpenAI-compatible endpoint. The default is Google AI Studio (Gemini free tier).
- A Mireye spend guard: the app counts its own lookups per UTC month and refuses a fetch past the limit.
- A point cache: a point fetched in the last day costs no lookup.
- No GET route fetches. CORS lets in only the local frontend.
- CI on GitHub Actions, with Dependabot.

## How the code flows

**A live run**

1. `frontend/src/components/AddressConsole.tsx` → `planAnalysis()` in `src/lib/address-api.ts` → `POST /analyze/plan`.
2. `backend/pluvial/api/analyze_routes.py: analyze_plan` → `analyze.plan()`:
   `geocode()` (cache table `geocode_cache`, then Nominatim at most once a second) → `build_sample_plan()` (9 points) → `lookups.lookups_needed()` (points not in `mireye_point_cache`) → `LookupLedger.summary()` (used and left this month). Nothing is fetched.
3. The user clicks "Use 9 lookups & run" → `streamEvents(runPath(id), {method: "POST"})` in `src/lib/stream.ts` reads the SSE stream with `fetch()`.
4. `analyze_routes._analysis_events`: `_ensure_model()` runs the model check once per server process. A failed check stops the run before any lookup is used. Then `analyze.fetch_samples()` → `lookups.fetch_points()`: cached points come from Postgres; the rest go in one `MireyeClient.fetch_batch()`, which first calls `LookupLedger.reserve(n)`.
5. The three cascades run (`agents/address_stream.py`). Each agent's model comes from `llm.model_for(role)`; every request goes through the one `AsyncOpenAI` client that `llm.configure()` set.

**The spend guard** (`backend/pluvial/mireye/lookups.py`)

`reserve(n)` opens a transaction, takes `pg_advisory_xact_lock`, sums `mireye_lookups.locations` since the start of the UTC month, refuses with `MonthlyLimitReached` if `used + n > limit`, and inserts a row. The lock is held until commit, so two runs cannot both see "10 left" and take 9 each. The row is written before the request and never given back. Mireye does not bill failed lookups, so the count can only be too high, which is the safe side.

The check sits in `MireyeClient.fetch_one` and `fetch_batch` (`mireye/client.py`), the only methods that send a fetch. Every caller (address run, chat, region search, bulk profiler, `/reprofile`) passes through it.

**Record and replay** (`backend/pluvial/llm.py`)

With `LLM_RECORD_DIR` set, an httpx transport saves each model reply under a hash of the request body. With `LLM_REPLAY_DIR` set, it answers from those files. CI replays a real Gemini run through the real Agents SDK loop with no key. Headers are never hashed or saved, so the key is never written.

## Why each choice

| Part | Choice | Why |
|---|---|---|
| Agents | OpenAI Agents SDK 0.27.0, Chat Completions mode | Already in the code; Chat Completions is what non-OpenAI endpoints speak. 0.27 sends Gemini's `thought_signature` back on tool calls when the model name has "gemini" in it. |
| Model | `gemini-3.5-flash-lite` for every role, on AI Studio's OpenAI-compatible endpoint | Free tier. Each Flash model allows 20 requests a day; a run makes 14-30, so only Flash-Lite can finish runs every day. It ran the whole flow in 33 s. One env var per role swaps the model, or `LLM_BASE_URL` the provider. |
| Tracing | off | The SDK would upload traces to OpenAI with a key that is not an OpenAI key. |
| Database | Postgres 18 from Homebrew | The code already targets Postgres; the owner chose no Docker. |
| Lookup count | own ledger table + advisory lock | Mireye has no balance endpoint, and its quote is always $0.00 inside the free tier. A count of events under a lock cannot be reset by deleting other rows. |
| Cache TTL | smallest `ttl_seconds` of the 23 fields (1 day) | A refetch is billed per location, not per field, so refreshing one stale field costs as much as all 23. The gauge fields expire daily, so a point is reused for one day. |
| Start script | bash | No new tool to install; each check prints one fix line. |
| CI | GitHub Actions, Postgres 18 service, actions pinned to commit SHAs | Same Postgres major as the Mac; a pinned SHA cannot be moved under us. |

Versions: openai-agents 0.27.0, openai 3.3.1, FastAPI 0.141.1, psycopg 3.3.4, Postgres 18.7, Next.js 16.5.2 (from 16.3.2, for an `npm audit` fix), ruff 0.17.7, pip-audit 2.10.1, uv 0.12.7, Node 26.

## Found on the way

- `_extract_credits()` looked for a `credits` key the new Mireye quote does not have, so it returned `None` and the old ceiling check never ran. Five places then guessed "fields x locations" (207 for an address), which no longer matches the bill.
- FastAPI 0.141 keeps routes of included routers out of `app.routes`. A test that looped over `app.routes` to check that fetching routes are POST-only passed without checking anything. The tests now read the OpenAPI schema.
- **The first live run failed on Gemini with 400 "invalid argument".** Gemini streams parallel tool calls as separate chunks with no `index`. The Agents SDK keys streamed tool calls by index, so three calls (`usgs_gage`, `moisture_history`, `consequence_surface`) became one call with the arguments `{"sample_id":1}{}{}`. The tool failed on that JSON, and Gemini refused the next request because its history held a call Gemini never made. The model check did not catch it: it does not stream and makes one call at a time. Fix: `ToolCallIndexTransport` in `pluvial/llm.py` gives each new call id its own index before the SDK reads the stream (`tests/test_llm_stream.py`). The SDK's `buffer_streamed_tool_calls` option does not fix this; its docs say it can only refuse such a response.
- **Gemini free-tier limits are per model and small.** Seen in 429 answers: 5 requests a minute (`gemini-3-flash`) and 20 a day (`gemini-3.6-flash`, which `gemini-3.5-flash` points to). One address run makes about 30 requests, three cascades at once. `RateLimitRetryTransport` waits out a per-minute 429 for the delay Gemini gives and retries a 503; a per-day 429 fails the run at once with Gemini's message. Google's public limits page does not list the text models; the numbers are shown only after sign-in at aistudio.google.com/rate-limit. Day quotas reset at midnight Pacific time.
- `GET /analyze/run` first returned 422, not 405: it matched `GET /analyze/{location_id}` with `location_id="run"`. The detail route is now `{location_id:int}`.
- Gemini's speed varies a lot on the free tier: a one-word request to `gemini-3.8-flash` took 89 seconds. The model check found it: 43 s for the tool call, then a timeout. `gemini-2.5-flash` returns 404 for new keys. Each request now has a 120 s limit, so a slow reply fails with a message instead of hanging the run.

## Mutation pass

Each rule was broken on purpose, one at a time, from a green baseline (24 passed before and after), and the named test had to fail. All 16 were caught.

| Mutation | Test that failed |
|---|---|
| remove the advisory lock | `test_two_runs_cannot_both_take_the_last_lookups` |
| remove `ledger.reserve` from `fetch_batch` | `test_a_fetch_past_the_monthly_limit_is_refused_before_any_request` |
| limit check off by one (`> limit + 1`) | same |
| sum from 1970, not from the month start | `test_the_count_resets_with_the_utc_month` |
| never read the cache | `test_a_cached_point_uses_no_lookup` |
| longest field TTL instead of shortest | `test_a_point_is_refetched_after_its_shortest_field_ttl` |
| cache a refused point | `test_a_refused_point_is_not_cached` |
| ignore `free_lookups_exhausted` | `test_free_lookups_exhausted_from_mireye_is_a_clear_error` |
| CORS `allow_origins=["*"]` | `test_cors_refuses_any_other_origin` (3 cases) |
| put `GET /analyze/run` back | `test_routes_that_fetch_do_not_answer_get` |
| drop the address length cap | `test_an_overlong_address_is_refused_before_any_work` |
| add the key to the model check's error text | `test_a_failed_model_check_does_not_show_the_key` |
| rename a row in `endpoints.md` | `test_every_endpoint_has_a_row` |
| remove the tool-call index fix | `test_parallel_tool_calls_without_index_get_their_own_index`, and live: `pluvial check-model` fails with Gemini's 400 |
| wait out any delay (cap removed), so a per-day 429 is retried | `test_a_per_day_limit_is_returned_at_once` |
| accept a stream cut by an error | `test_a_stream_cut_by_an_error_inside_it_is_sent_again` |

The bundle check was proven the same way: a planted canary value in `.next/static` made `npm run check:secrets` exit 1.

## Interview questions

**Why count Mireye lookups yourself instead of asking Mireye?**
Mireye has no balance endpoint, and its quote says $0.00 inside the free tier and does not count the remaining free lookups. Past 500 a month it bills from the wallet. The only safe limit is one the app keeps itself: one row per fetch, summed per UTC month, checked under a lock before the request.

**How do you stop two runs from both taking the last lookups?**
`reserve()` takes a transaction-scoped Postgres advisory lock before it reads the sum, and holds it until the insert commits. The test adds a pause between the check and the insert in two threads; without the lock both take 6 of 10, with it one is refused.

**How does CI test an LLM agent loop with no API key?**
The model client gets an httpx transport. When recording, it saves each reply under a hash of the request body; in CI it answers from those files. The SDK, the tools and the typed outputs all run for real. If a prompt changes, its hash changes, the replay has no answer, and the test fails, so the recording cannot go stale quietly.
