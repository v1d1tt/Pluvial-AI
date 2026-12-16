# Slice 2: saved runs and replay

## What was built

A live run depends on Mireye, Gemini, Nominatim and NOAA. If any of them is
down or slow during a demo, the demo fails. This slice is the safety net:

- Every live run is saved as it streams: the plan, every event with its time
  offset, the model, the date, the status and the lookups used.
- `GET /runs` lists saved runs; `GET /runs/{run_id}` returns one run with its
  plan and events. Both read only Postgres.
- A **Saved runs** page (`/runs`) and a player on the address screen
  (`/address?run=N`): play, pause, restart, 1×/2×/4×/8× speed, a "saved run"
  label with the date and the model, and **Export JSON**.
- Vitest for the frontend, with a reducer test on a real recorded run.

## How the code flows

**Saving a run**

1. `POST /analyze/plan` (`backend/pluvial/api/analyze_routes.py: analyze_plan`)
   now also calls `saved_runs.save_plan()`, which stores the plan it returns in
   `location_plans`. A replay starts from this exact plan, as the live screen did.
2. `POST /analyze/run` wraps the live generator:
   `saved_runs.record(_analysis_events(id), model=llm.model_for("reasoning"))`.
3. `record()` (`backend/pluvial/saved_runs.py`) yields every SSE frame to the
   browser unchanged. For each frame it parses the `data:` JSON and keeps
   `{"t_ms": ms since the start, "event": ...}`.
4. When the stream ends, `record()`'s `finally` block calls `save_run()`. It
   runs in every case: the run finished (`done`), sent an `error` event
   (`error`), or the browser left and Starlette closed the generator
   (`incomplete`). A run that stopped before its `location` event (no Mireye
   account, a failed model check) showed nothing, so it is not saved.

**Playing a run**

1. `/runs` → `SavedRunList.tsx` → `listRuns()` in `src/lib/address-api.ts` → `GET /runs`.
2. **Play** opens `/address?run=N` → `AddressConsole` gets `runId` → `getRun()` → `GET /runs/N`.
3. `ReplayPlayer` (`src/lib/replay.ts`) runs a 50 ms timer. Each tick moves a
   run-time cursor forward by `elapsed × speed` and hands every event with
   `t_ms <= cursor` to `onEvent`.
4. `onStart` dispatches `{kind: "plan"}` and `{kind: "running"}`; `onEvent`
   dispatches `{kind: "event"}`; `onEnd` dispatches `{kind: "running", false}`.
   These are the same reducer actions `doRun()` uses for a live run, so the
   map, lanes and rulings are drawn by the same code.
5. The address box, quote gate and chat are hidden in replay mode: a replay
   must never spend a lookup or a model call.

## Why each choice

| Part | Choice | Why |
|---|---|---|
| Where to record | wrap the SSE generator in the route | One place sees exactly what the browser got. Recording inside each producer (fetch loop, three cascades) would need four hooks and could miss an event. |
| Save in `finally` | not after the loop | A run that failed or was cut off is still worth seeing: it shows what went wrong. The test closes the generator the way Starlette does on a disconnect. |
| Storage | one row per run, events in a JSONB list | A run is always read whole and in order; a row per event adds joins and gains nothing. A run is about 100 events (65 KB). |
| Save the plan | new `location_plans` table | The live screen starts from the plan `/analyze/plan` returned (bearings, lookups needed). Rebuilding it from events would give a slightly different screen. A new table, not a column, so no migration of an existing table. |
| Replay in the browser | not a server-side SSE replay | The player needs pause, restart and speed. A server stream can only go forward, and it would hold a connection open for minutes. |
| Player time | `Date.now()` and `setInterval` | Simple, and Vitest's fake timers control both, so the tests run in milliseconds. |
| Frontend tests | Vitest 5.1.2 | The PRD named Vitest; it runs TypeScript with no build step. It needs `@types/node` 22 or newer, so `@types/node` moved from 20 to 24, the Node version CI uses. |
| Export | a Blob download in the browser | It saves the same JSON that `GET /runs/{id}` returns, so an exported file is also a test fixture. No new endpoint. |

Versions: FastAPI 0.141.1, psycopg 3.3.4, Postgres 18.7, Next.js 16.5.2,
React 19.2.8, Vitest 5.1.2, Node 24 (CI) / 26 (Mac).

## Tests

- `backend/tests/test_saved_runs.py`: a whole recorded run (real routes, real
  Agents SDK loop, recorded Mireye and Gemini replies) is saved; the saved
  events equal the streamed ones; offsets come from the clock; failed and
  cut-off runs are saved with the right status; a run with nothing on screen
  is not saved; reading saved runs works with every Python socket blocked and
  no keys set.
- `frontend/src/lib/replay.test.ts`: the fixture
  `src/lib/__fixtures__/saved-run-brenham.json` is that same recorded run, read
  back from `GET /runs/1` (rebuild it with
  `WRITE_RUN_FIXTURE=1 uv run pytest tests/test_saved_runs.py`). The test folds
  it two ways: as a live stream (the SSE text cut into 97-byte chunks through
  the real `streamEvents()` parser) and through the player at 1× and 8×. The
  final screen states must be equal. Only the lane entries' React keys
  (`seq`) are left out, because they are unique per page by design.
- Player controls: pause keeps the time since the last tick, speed, restart,
  and which events are due.

## Checked for real

With the backend on a scratch database holding the Brenham run, the `/runs`
list and the player worked in the browser: the label, controls, counter,
points, triage and the three rulings. Then every request to a host other than
this Mac was blocked inside the page (35 OpenStreetMap tile requests were
refused), and the run was opened again: it played to the end with all points,
lanes and rulings. Only the street picture behind the map was blank.

**Known limit:** the street tiles come from tile.openstreetmap.org. With the
internet off, the replay works but the map has no streets under the points.

## Mutation pass

From a green baseline (7 backend, 6 frontend tests, run twice), each rule was
broken on purpose, one at a time. All 12 were caught.

| Mutation | Test that failed |
|---|---|
| an `error` event does not set status `error` | `test_a_run_that_fails_is_saved_with_its_error` |
| a finished run is never marked `done` | `test_a_live_run_is_saved_with_every_streamed_event`, `test_time_offsets_come_from_when_each_event_was_sent` |
| offsets not measured from the start | `test_time_offsets_come_from_when_each_event_was_sent` |
| save runs that have no `location` event | `test_a_run_that_stops_before_the_location_is_not_saved` |
| save only when the stream ends normally | `test_a_run_the_browser_left_is_saved_as_incomplete` |
| the plan is not saved | `test_a_live_run_is_saved_with_every_streamed_event` |
| an unknown run gives `{}`, not 404 | `test_an_unknown_run_is_404` |
| speed ignored | `speed makes time pass faster` |
| pause drops the time since the last tick | `plays on time, pauses and goes on from where it stopped` (first survived: the test paused exactly on a tick; it now pauses between ticks) |
| restart does not reset the screen | `restart plays again from the first event` |
| an event at the cursor is not yet due | `dueUntil finds the first event not yet due` |
| one event dropped and one doubled | `gives the same final screen as the live stream` |

## Interview questions

**How do you make sure a replay looks exactly like the live run?**
There is no second renderer. The player hands the recorded events to the same
reducer actions the live stream uses. A test folds one real recorded run both
ways, as a chunked SSE stream through the real parser and through the player,
and asserts the two final states are equal.

**What happens to the recording if the browser closes mid-run?**
Starlette closes the response generator. That runs `record()`'s `finally`
block, which saves what was streamed so far with status `incomplete`. The
test closes the generator the same way with `aclose()`.

**Why does the player run in the browser and not stream from the server?**
Pause, restart and speed need random access to the timeline. The browser
already has the whole run (about 65 KB), so it can jump anywhere, and the
server holds no connection open. A server-side replay could only go forward
at one speed.
