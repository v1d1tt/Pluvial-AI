# 06 Architecture: deeper modules, fewer copies

## What was done

A pass over the seams between the hackathon code and the upgrade code. No
behaviour changed: the API's OpenAPI document is the same before and after,
and the error messages the pages show are the same (new tests pin them).

| Change | Before | After |
|---|---|---|
| `app.py` | the app, CORS, lifespan, and every Houston route (~290 lines) | only puts the routers together (~70 lines) |
| `api/houston_routes.py` (new) | - | queue, segments, reprofile, street lookup, stats, verdicts |
| Haversine | a second copy in `app.py` | one `geo.sample_plan.haversine_m`, already used by the stations and the explorer |
| Ruling JSON columns | the same three renames in three places | `dal.rename_ruling_columns(row)` |
| A run's plan | the route built an `AnalysisPlan` by hand with dummy fields | `AnalysisPlan.from_rows(location, samples)` in `analyze.py` |
| Frontend fetch | `API_BASE` defined three times; seven copies of fetch, check `ok`, throw | `lib/http.ts`: `API_BASE`, `requestJson`, one `HttpError` with the status |
| Error types | `PlanError` and `LookupError`, the same class twice | `HttpError` |
| Dead code | `fetchSegment` (no caller) | removed |

## How the code flows now

- Backend: `api/app.py` -> `include_router` for `analyze_routes`,
  `chat_routes`, `runs_routes`, `houston_routes`. A reader finds a route by
  its product: address mode, chat, replay, or the Houston board.
- Frontend: a page -> `lib/api.ts` (Houston) or `lib/address-api.ts`
  (address mode) -> `lib/http.ts requestJson` -> `fetch`. Streams go
  through `lib/stream.ts streamEvents`, on the same `API_BASE`.

## Why these choices

- **The deletion test.** Delete `requestJson` and the same eight lines come
  back in seven functions. Delete `rename_ruling_columns` and three places
  must agree on three column names again. Both earn their place.
- **A seam left alone.** `mireye/wrapper.py` (old: segment cache, per-run
  ceiling) and `mireye/lookups.py` (new: point cache, monthly ledger) look
  alike but cache different things for different products. Merging them
  would make one shallow module with two modes. Both already share the one
  spend guard: the client calls `LookupLedger.reserve` before every fetch.
- **Small moves, one test run each.** Each move ran the full backend and
  frontend tests before the next, so a failure points at one change.

## Interview questions

**Q: How do you prove a refactor changed no behaviour?**
A: Pin the outside. Here the OpenAPI document of the app was compared
before and after the router split (identical), every backend and frontend
test passed after each move, and new tests pin the exact error messages
the pages show, so the fetch helper could not change them silently.

**Q: Why split the Houston routes out of `app.py`?**
A: Two products share one app. With both in one file, a reader had to know
the history to know which routes belong to which screen. Now the file list
says it, and `app.py` is short enough to read in one go: the middleware,
the lifespan and the routers.

**Q: When do you not merge two similar modules?**
A: When they vary for different reasons. The segment wrapper and the point
cache both "cache Mireye", but they key on different things and serve
different flows. A shared module would need a mode flag, which is a sign of
a shallow interface.
