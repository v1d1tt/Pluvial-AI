# 05 States: making the hidden state machines explicit

## What was done

The app had several state machines that were never written down. Each one
lived as a few booleans or as a guess read from database rows. This pass
gave each one a name, a fixed list of states and tests for the moves
between them.

| Machine | Before | After |
|---|---|---|
| A plan's life (backend) | "has any sample a profile?" checked inline | `dal.location_phase()`: `planned`, `fetched`, `ruled`. `GET /analyze/{id}` returns it |
| A run of one plan (backend) | two requests could both pass the check and both spend lookups | a Postgres advisory lock per plan; the second request gets an error event and fetches nothing |
| Saved run status (backend) | `done` only if the generator ran to its end | `RunStatus` literal; `done` when the last event is `done`, even if the browser left right after it |
| The analysis screen (frontend) | `running`, `finished`, `error`, `restored` booleans | one `phase`: `idle`, `planned`, `running`, `done`, `failed`, `interrupted` |
| The replay player (frontend) | `timer !== null` and a `started` flag, copied into React state by hand | one `status`: `idle`, `playing`, `paused`, `ended`, sent to the screen by `onStatus` |
| Plan and lookup requests (frontend) | the last answer to arrive won | a request number; only the newest request may change the screen |

## Bugs this fixed

1. **A failed run offered to spend lookups again.** After an `error` event
   the old screen had `running = false` and `finished = false`, so the
   "Use 9 lookups & run" button came back. The server then refused, since
   the plan was already fetched. Now the phase is `failed`, and the screen
   offers "Plan again" (cached points cost no lookup).
2. **A cut stream looked like a new plan.** A stream that ended with no
   `done` and no `error` also brought the button back. Now it is
   `interrupted`.
3. **A restored plan with no rulings looked finished.** `?location=N` for a
   plan that stopped after the fetch showed "no ruling" as if the run had
   ended. The API now says `phase: "fetched"`, and the screen shows it as
   stopped.
4. **Two runs of one plan at once.** Two clicks or two tabs could both pass
   the "already fetched?" check before either wrote a point. The advisory
   lock closes that gap.
5. **A finished run saved as incomplete.** If the browser closed right
   after `done`, the saved run said `incomplete` though the rulings were
   recorded.

## How the code flows

- `POST /analyze/run` -> `analyze_routes._analysis_events` -> takes
  `pg_try_advisory_lock(RUN_LOCK_CLASS, location_id)` -> `dal.location_phase`
  must be `planned` -> fetch -> cascade -> `record_rulings` -> `done`.
- `saved_runs.record` wraps that stream and calls `_status(events)` when it
  ends.
- Frontend: `AddressConsole.doRun` dispatches `started`, then every event,
  then `ended`. `analysis-state.reduce` moves the phase. `canRun(state)` and
  `stoppedEarly(state)` decide which bar is on screen.
- The replay player calls the same reducer with the same actions, so a
  replay ends in the same phase as the live run it recorded.

## Why these choices

- **A derived phase, not a new column.** The rows already hold the truth
  (samples with profiles, rulings). A stored status column could drift from
  them. The function reads the rows and gives the answer a name.
- **An advisory lock, not a row flag.** A session lock is freed when the
  connection closes, so a crashed run never leaves a plan stuck as
  "running". The app is local only, so the PgBouncer limit on session locks
  does not apply.
- **Guarded moves.** `done` and `error` events move the phase only from
  `running`. A chat turn after a finished run can show an error without
  making the finished analysis look failed.

## Interview questions

**Q: Why replace four booleans with one phase field?**
A: Four booleans give 16 combinations, and most are not real states (for
example running and finished at once). The screen read them in different
ways and showed the wrong button after an error. One field with six values
makes the wrong combinations impossible, and each bar on screen asks one
question (`canRun`, `stoppedEarly`).

**Q: How do you stop two requests from spending the same lookups?**
A: The check "is this plan fetched?" and the fetch are not one atomic step.
A Postgres advisory lock keyed on the plan id makes them one critical
section. `pg_try_advisory_lock` does not wait: the second request gets an
error at once and sends nothing to Mireye. A test holds the lock from a
second connection and checks that no batch was sent.

**Q: Why keep the location phase derived from rows?**
A: One source of truth. If a status column and the rows disagreed, which one
would be right? Deriving the phase makes that question impossible.
