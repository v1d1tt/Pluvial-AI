# Pluvial-AI

> Status: under upgrade. Slice 1 is done: the app runs on a Mac at $0 with one
> command (`./demo.sh`), on Gemini's free tier and Mireye's free lookups. The
> saved-runs replay (slice 2) and the Houston backtest (slice 3) come next.

Enter any US address. Real ground data is fetched from Mireye at the moment
you ask, three pairs of agents argue over it, and every claim they make is
anchored to a specific sampled point on a map.

Two surfaces share one codebase:

- **Address mode** (`/address`) is the product. Nine points are planned
  around a geocoded address, counted against the month's Mireye lookups, and
  — only after you confirm — fetched live. Three independent adversarial
  cascades (foundation, service lines, subsidence) then argue over them and
  stream their reasoning as it happens. Fetched points are cached only for
  as long as Mireye says each value stays valid (one day for the river-gauge
  fields, so one day per point).
- **The Houston 311 board** (`/board`, `/lookup`, `/case/{id}`) is the
  evaluation proving ground: 395,783 real complaints, snapped to streets,
  with recorded verdicts and a backtest against escalation labels. It is how
  the reasoning is measured, not what the product does.

## Address mode

```
address → geocode → 9-point sample plan → lookups needed / left  (uses none)
                                            ↓ you confirm
          cache, then one Mireye batch for the rest → map paints
                                            ↓
                 Triage → 3 × (Investigator ⇄ Skeptic → Adjudicator)
                                            ↓
              foundation / service_lines / subsidence, each high | elevated
                                            | low | unresolved
```

**Every claim carries a `sample_id`.** For a claim to anchor to a point on
the map, the agent has to say which sampled point it read the value at.
That one contract is what the whole visualisation falls out of: a claim
pulses the point it cites, and a veto greys the points it invalidates.

**Nine points, not one.** One property point, four frontage points on a 30m
cross, four neighbourhood points 150m out on the diagonals. A buried service
line runs down the street rather than through the lot centroid, and SSURGO
map units change across short distances — so this is what lets the system
report that a lot straddles two map units. A single point cannot produce
that finding.

**`unresolved` is a finding, not a failure.** Where the dominant SSURGO
component is `Urban land`, no shrink-swell, drainage or hydrologic-group
value exists. The system says so, names what is unknown and what would
settle it, and refuses to say `low` — which would read as "safe". Houston's
measured soil-usable rate at scale is 20.5% (207/1010 profiled segments) and
the NYC negative control returned 0 of 10, so this is a real product
boundary: the system answers well for suburban and rural property, which is
where expansive-soil damage actually occurs. The `subsidence` ruling still
resolves in urban cores, because karst fields come from USGS mapping rather
than SSURGO components and survive the gate.

**Nothing spends without a click.** `POST /analyze/plan` geocodes, plans and
counts the lookups, and has no code path that can fetch. `POST /analyze/run`
is the only path that fetches, and it needs a `location_id` only the plan
endpoint mints. No GET route fetches. The conversational layer follows the
same rule: its spending tools quote and stop, and confirmation lives behind
`POST /chat/confirm`, which the agent cannot reach.

**A monthly lookup limit the app enforces itself.** Mireye's free plan gives
500 lookups a UTC month, counted per location, and has no balance endpoint.
Every fetch reserves its locations in a Postgres ledger first (under a lock)
and is refused if it would pass `MIREYE_MONTHLY_LIMIT` (450 by default).

**Ask it questions.** Once the rulings land, an orchestrator agent answers
from the evidence already fetched — why a point was vetoed, how two points
differ, what would reopen a ruling — or proposes fetching more. "What about
the back of the lot?" produces a quote; confirming it fetches one new point
and the map updates.

**Regional search.** `search_region` traverses a metro adaptively: a sparse
grid, then subdivision only where the ground scores well or where neighbours
disagree, up to three levels and a lookup ceiling (at most 100). The scoring objective is
a search heuristic and never a verdict — it decides only where to spend the
next lookup, and every ruling still comes from the adversarial cascade with
cited evidence. A grid returns *areas*, not addresses; the honest journey is
screen the metro, shortlist a neighbourhood, then analyse a specific address.

## Saved runs and replay

Every live run is saved as it streams: the plan, each event with its time
offset (points and their values, agent claims, rulings), the model and the
date. The **Saved runs** page (`/runs`) lists them; **Play** opens the run on
the same address screen, labelled "saved run" with its date and model, with
play, pause, restart and 1×-8× speed. The player feeds the recorded events
to the same reducer a live run uses, so a replay cannot draw anything the
live run did not. A replay uses no Mireye lookup, no model call and no
internet (only the street tiles behind the map need the internet; the
points, lanes and rulings draw without them). **Export JSON** saves the run
to a file, for the demo video or as a test fixture.

A run recorded on cached replies can finish in under a second, too fast to
read. The player spaces such events out to a minimum reading time per
event type (a claim, a message, a ruling) and says so in the bar; a recorded
gap that is already long enough is kept as it was.

```bash
cd frontend && npm test   # replay gives the same final screen as the live stream
```

## Why Houston (for the evaluation)

Houston sits on Vertisol clay that moves 1–4 inches through a wet–dry cycle. That movement — not the soil's mere existence — is what breaks pipes, and 311 complaints are the earliest, noisiest signal the city already has. Verified during design: Houston SSURGO returns usable soil data at 11/12 sampled points (vs. NYC's 3/12, where the dominant component is `Urban land` with no drainage or shrink-swell data at all).

## Architecture

```
Ingestor (ETL)  →  Triage  →  Investigator ⇄ Skeptic  →  Adjudicator  →  memory
                                                                            ↑
                                                                      Calibrator (weekly)
```

- **Data**: Mireye (soil, drainage, karst, consequence fields) + Houston 311 CRIS extracts + NOAA NCEI daily precipitation (the moisture trigger) + US Drought Monitor (coarse corroborator).
- **Enrichment**: Soil Movement Potential (spatial) × Movement Trigger State (temporal, requires memory) × Void Formation Likelihood, kept separate from a Consequence surface. No formula combines them — the agents argue over thresholded facts.
- **Memory**: local Postgres 18 (Homebrew). Mireye points are cached per field TTL; Houston segment dossiers are kept once fetched. Every verdict carries an invalidation condition; the weekly Calibrator re-opens closed cases when the ground's physical state changes, unprompted.

## Repo layout

```
backend/pluvial/
  analyze.py  address mode's pipeline: geocode, plan, quote, fetch
  geo/        sampling geometry (pure), regional-search traversal rules (pure)
  ingest/     Houston 311 parser, OSM street snapping, NOAA/USDM moisture sync,
              bundled GHCN station list for national moisture resolution
  mireye/     field selection, REST client, wrapped agent-facing tool, bulk profiler
  memory/     Postgres schema, in-place migrations, typed data access layer
  agents/     address_cascade + address_stream (product), cascade (evaluation),
              orchestrator (chat), region_search, Calibrator, reawakening loop
  eval/       backtest (triage and address modes), NYC negative control, ablations
  api/        FastAPI
                address mode  POST /analyze/plan, GET|POST /analyze/run (SSE),
                              GET /analyze/{id}, POST /chat (SSE),
                              POST|GET /chat/confirm (SSE)
                evaluation    GET /queue, /segments/{id}, /lookup?address=, /stats,
                              /verdicts, /verdicts/{id}; POST /reprofile/{id}
frontend/src/
  app/address/  the product surface
  components/   GroundMap (MapLibre), ThreatLane, SampleInspector, ChatComposer,
                QueueBoard/CaseFile/AddressLookup (the Houston evaluation view)
  lib/          SSE client, the event→state reducer that binds claims to points
```

`POST /cascade/run` is deliberately gone. It pinned the Mireye wrapper at
`ceiling=0`, so the one control advertised as proof the system was live
provably never called Mireye — it re-reasoned over a profile fetched months
earlier at build time.

## Run it locally

Runs on macOS with Homebrew. Cost: $0 (Gemini free tier, Mireye free lookups).

1. Install the tools once (Homebrew 7.0.21, formula `postgresql@18` 18.7):

   ```bash
   brew install postgresql@18 uv node
   brew services start postgresql@18
   ```

2. Put two keys in `backend/.env` (git-ignored; `./demo.sh` makes the file from
   `.env.example`). Copy each key, then paste the matching line:

   ```bash
   printf 'MIREYE_API_KEY_1=%s\n' "$(pbpaste)" >> backend/.env   # mireye.com, free plan
   printf 'LLM_API_KEY=%s\n' "$(pbpaste)" >> backend/.env        # aistudio.google.com/apikey
   ```

3. Start it:

   ```bash
   ./demo.sh            # checks, starts backend :8811 and frontend :3000, opens /address
   ./demo.sh --check    # checks only
   ```

`./demo.sh` checks Postgres, uv, Node and the keys (one fix line for each
missing item), makes the `pluvial` and `pluvial_test` databases on first
run, installs packages, runs a model check (a streamed run with two tool calls in one turn and a typed answer, like the agents use), prints this month's Mireye lookups, then starts both servers.
Ctrl+C stops both.

Settings in `backend/.env` (all optional except the two keys):

| Name | Default | Meaning |
|---|---|---|
| `LLM_BASE_URL` | Google AI Studio's OpenAI-compatible endpoint | any OpenAI-compatible endpoint |
| `LLM_MODEL_TRIAGE`, `LLM_MODEL_REASONING`, `LLM_MODEL_ORCHESTRATOR` | `gemini-3.5-flash-lite` | model per agent role (triage; the cascades; chat) |

Why Flash-Lite: on the free tier each Flash model allows only 20 requests a
day, and one address run makes about 14-30. The app waits out the
per-minute limits by itself. A per-day limit stops the run with Gemini's
message; it resets at midnight Pacific time.
| `MIREYE_MONTHLY_LIMIT` | 450 | Mireye lookups allowed per UTC month (500 are free) |
| `DATABASE_URL` | `postgresql://localhost:5432/pluvial` | the local database |

From the command line, with the same two-step gate the UI uses:

```bash
cd backend
uv run pluvial lookups                                            # used / left this month
uv run pluvial analyze-address "100 W Alamo St, Brenham, TX"      # plan only, uses no lookup
uv run pluvial analyze-address "100 W Alamo St, Brenham, TX" --confirm   # fetch and run
```

One address uses up to 9 lookups (points still in the cache use none), so
450 lookups is about 50 new addresses a month.

## Houston backtest and R report

The reasoning is measured against real Houston 311 complaints: did the
cascade flag the complaints that escalated (a major leak or valve case, or
another complaint on the same street) in the next 30 days?

**Results:** [docs/report/backtest.md](docs/report/backtest.md), an R +
Quarto report with exact confidence intervals, a test against chance, the
comparison with the hackathon's gpt-4o run, the soil honesty gate (with an
NYC negative control) and error analysis. CI renders it again from the
committed results and fails if it differs.

To rebuild it (only needed for the backtest and the `/board` pages;
address mode does not use any of it):

```bash
cd backend

# 1. Free data from scratch: Houston 311 2026 extract (~300 MB), Geofabrik
#    Texas OSM (~730 MB), NOAA NCEI rain, USDM drought. Prints row counts.
uv run python -m pluvial.cli rebuild-data

# 2. One Mireye profile per backtest case (50 lookups). Prints a free quote;
#    add --confirm to spend.
uv run python -m pluvial.cli profile-backtest-cases

# 3. The backtest on Gemini (resumable: run it again after a daily limit)
#    and the NYC negative control (10 lookups).
uv run python -m pluvial.cli backtest
uv run python -m pluvial.cli negative-control --run-full

# 4. The report (needs R and Quarto: brew install r; brew install --cask quarto)
cd .. && quarto render docs/report/backtest.qmd
```

Weekly maintenance for the board (design spec §5.1):

```bash
uv run python -m pluvial.cli calibrate    # outcome harvest, precision metrics, guidance diff
uv run python -m pluvial.cli reawaken     # re-open closed verdicts whose ground truth changed
```

## Tests

```bash
cd backend && uv run pytest -v      # needs the local pluvial_test database
cd frontend && npm run lint && npm run build && npm run check:secrets
```

The backend tests need no keys. They cover the monthly lookup limit (refusal
before any request, the UTC month reset, two runs racing for the last
lookups), the point cache and its TTL, the removed GET routes, CORS, input
caps, and keys never showing in logs or errors. One test runs a whole
address run through the real routes and the real Agents SDK loop, with a
recorded Mireye batch and recorded Gemini replies. `check:secrets` fails if
any key value is in the browser bundle.

CI (GitHub Actions) runs all of this on every push and pull request,
against a Postgres 18 service, plus `pip-audit` and `npm audit`. Dependabot
opens weekly updates; patch and minor updates merge themselves once CI passes.

## Current status

- **Data pipeline is complete and verified against real data.** All five Houston 311 extracts (2022 through 2026-08, ~1.7GB) are downloaded, byte-verified against the server, and ingested: **395,783 clean, geocoded, deduplicated water/sewer/drainage complaints**, spanning January 2022 through the day this was run. Two real bugs were found and fixed against the live extracts (not caught by synthetic fixtures alone): the export re-inserts its full header line every ~30k rows (a naive parser tries to convert the literal string "Latitude" to a coordinate and crashes), and an early parsing approach silently dropped the first several data rows on every file. Both have regression tests. One data-integrity bug was also caught and corrected: a file originally downloaded as "2026 YTD" was actually Houston's archived "2021 (Jul-Dec)" extract under a URL that doesn't encode the year — the correct current-year source is the "MTD" (month-to-date) file, which is now what's ingested.
- **Street segmentation is complete.** 168,341 Houston-area street segments extracted from a local Geofabrik Texas OSM PBF extract (not the live Overpass API — see below), with **99.5% of complaints (393,940/395,783) successfully snapped** to a segment within 150m.
- **Why a local PBF instead of Overpass:** the shared Overpass API instance proved unreliable for a scripted multi-tile job — it cycled between working normally and refusing every connection within the same session (confirmed via direct `curl` testing, not just our client code), independent of request pacing or backoff strategy. Since street geometry doesn't change week to week, a one-time local extract removes that live dependency entirely rather than working around it. `snap-streets` now uses the PBF path by default; the original Overpass path is kept as `snap-streets-overpass` for environments where the ~715MB download isn't practical.
- Backend and frontend scaffolds build and run end-to-end (verified live: FastAPI `/healthz`, `/queue`, `/segments/{id}`, `/lookup?address=`, `POST /reprofile/{id}` all respond correctly against live data; Next.js dispatcher board renders against the live API).
- **`sync-complaints` (new pipeline stage).** 311 ingest only ever wrote to the DuckDB warehouse — nothing copied complaints into the SQLite memory store the agents actually query, so `backtest`/`reawaken`/live cascade runs would have silently seen zero complaints. Now syncs 168,341 street segments + 395,783 complaints from DuckDB into SQLite.
- **`profile-study-area` run live** against a real Mireye account: 295+ Houston segments bulk-profiled so far (ongoing at larger scale), skipping any segment already cached rather than re-spending on it.
- **Agent cascade run live end-to-end** (Triage → Investigator → Skeptic → Adjudicator) against real Houston 311 complaints and real OpenAI + cached Mireye data. Found and fixed a real bug in the process: the OpenAI Agents SDK dispatches sync tool calls onto worker threads, and the SQLite connection's default `check_same_thread=True` made every `mireye_profile`/`dossier_lookup` call crash — the model would retry until `MaxTurnsExceeded`. This broke every live run before the fix.
- **Public address-lookup surface built**: `GET /lookup?address=` geocodes via Nominatim, finds the nearest known street segment (bounding-box pre-filter + haversine), and returns its physical profile, verdict history, and a link to the county assessor — ending at the segment, never the parcel/owner, per the budget's scope line.
- **Eval harness run live**: backtest (n=50), NYC negative control (n=10), and both ablations (`no_moisture`, `no_memory`, n=30) have real numbers — see [`docs/eval-report-2026-08-24.md`](docs/eval-report-2026-08-24.md). Headline: 78.6% precision / 30.6% recall; the `soil_usable` honesty gate held at 0% false soil claims on NYC; removing memory/precedent access roughly halves recall. NYC negative control is still only n=10 — real-scale run needs more Mireye budget headroom.
- **Calibrator and reawakening loop run live** (design spec §5.1, Phase 6's "done when" bar). Three calibration passes recorded (`calibration` table, versions 1–3): outcome harvest, per-stratum precision, and the reporting-bias weighting are all computing against real verdicts — no threshold has crossed the precision floor yet at this sample size (n≤7 per stratum), so no guidance diff has fired. Separately, `reawaken` has now reopened **21 previously-closed verdicts** unprompted across two live passes, including 3 that flipped from `monitor`/`close` to `inspect` — concrete proof the invalidation-condition loop works end to end, not just in code. The most recent pass ran after `sync-moisture` populated 117 days of moisture history (previously empty, which meant trigger-state-based conditions couldn't be evaluated); current trigger state is `stable`, so this batch's reopenings were driven by the complaint-recurrence condition, not a moisture-state change — a live drought-break-triggered reopening is still unobserved.
- **Memory store ported from SQLite to Neon Postgres**, with no behavior change: the full dataset (168,357 segments, 395,783 complaints, 83 verdicts, 117 days of moisture history, 3 calibration versions, 12 outcomes) was migrated and verified row-for-row, all 22 tests pass against a Postgres test schema, and the live API's `/stats`, `/queue`, `/segments/{id}`, `/verdicts`, and `/lookup` all reproduce the pre-migration data exactly. Removes the local-SQLite-file constraint that was blocking deployment.
- **Regional search run live end-to-end, all three levels.** A metro search over San Antonio traversed level 0 → 1 → 2 (64 cells total) for 1,472 of a 3,000-credit budget and returned `exhausted_budget=False`, then ran full three-cascade adjudication on the top 3 survivors. The design's central claim — that the objective score only decides where to look, never what is true — showed up unprompted in the result: the lowest-scoring survivor (0.81) came back `high` on all three threats, while the two higher-scoring survivors came back lower severities. A separate chat-driven search correctly stopped after level 0 and reported `exhausted_budget=True` when its ceiling didn't cover a second level.
- **Mireye account failover**, added after a live run silently went nowhere on an exhausted key. `MireyeClientPool` fails over to the next configured account and remembers which are spent for the life of the process; a batch counts as exhausted if *any* location in it was refused, not all, since that's how the allowance actually runs out mid-chunk. When every account is spent it raises rather than returning nothing — a fetch that couldn't be paid for must never be recorded as ground with nothing under it.
- **Four resilience bugs found only by real runs, not by tests**, each now fixed and regression-tested: Neon's `idle_in_transaction_session_timeout` (5 minutes) killed an analysis whose Mireye batch took longer than that to resolve, losing nine paid-for points — the streaming endpoints now hold `autocommit` connections instead of an open transaction. The Mireye client only retried timeouts, so a dropped connection (`SSL: UNEXPECTED_EOF_WHILE_READING`) killed a regional search after it had already scored 16 cells — it now retries every `httpx.TransportError`. A 2-day moisture-freshness window was tighter than NOAA's own publication lag, so an already-current region was re-synced on every query, and the sync had no timeout — a slow NOAA could stall a run the user had already paid for; the window is now 7 days and the sync is capped at 45 seconds and never fatal. And a chat-driven regional search's survivor adjudication reused the exact same event lanes the primary analysis view was reading from, so its own triage line and threat rulings silently overwrote whichever address a reviewer was looking at — every non-primary cascade run now gets a distinct, prefixed lane.
- **Address-mode evaluation run and reported, stratified honestly.** 44.4% precision / 11.1% recall pooled over the same 50 pinned cases the published triage number covers — but 38 of those 50 sit on Urban land, where the correct answer is `unresolved`, and 30 of those 38 were true failures, so almost the entire recall gap is the scorer counting a correct refusal as a miss rather than a reasoning failure. On the 12 cases where the ground was actually readable, recall is 66.7% — more than double the triage number, on too few positives to lean on. The harness now reports both strata unconditionally (`by_soil_usable`) so neither number can be quoted without the other; see [`docs/eval-address-mode-2026-08-25.md`](docs/eval-address-mode-2026-08-25.md).
- **The address page's own rendering, fixed after driving it live in a real browser rather than just reading the code.** The page had no height ceiling, so a full run grew the document to ~5,700px instead of scrolling its three lanes internally, pushing the chat composer off screen — a route-scoped layout now bounds it to the viewport. Lane entries were keyed on the backend's per-SSE-request sequence number, which restarts at 1 on every `/analyze/run`, `/chat`, and `/chat/confirm` call, so a session spanning several requests could assign two entries the same React key; entries are now keyed by a counter unique for the page's lifetime. And a ruling's footer had no `overflow` or `min-height` set, so flexbox refused to shrink it below its own content size (244px, observed, inside a 111px-tall lane) and starved the claims/evidence above it down to a 16px sliver with the footer's text visibly bleeding past its border — the footer now caps and scrolls internally, and the evidence pane keeps a guaranteed minimum height.
- **UI refined, same look.** The map uses recoloured OpenFreeMap vector tiles that match the brown palette, the threat lanes are an accordion with no inner scroll, labels are plain sentence case, and the loading, error and not-found states are the same on every page. Before and after screenshots of every route are in [`docs/screens/`](docs/screens/), made by `frontend/scripts/screens/shoot.py`. Notes: [`docs/learning/04-ui.md`](docs/learning/04-ui.md).
- **Explicit run states.** A plan is `planned`, `fetched` or `ruled` (the API returns it), and only one request can run a plan at a time. The address screen has one phase (`idle`, `planned`, `running`, `done`, `failed`, `interrupted`), so a run that stops early offers "Plan again" instead of the button that spends lookups. The replay player has one status (`idle`, `playing`, `paused`, `ended`). Notes: [`docs/learning/05-states.md`](docs/learning/05-states.md).
- **Cleaner seams, same behaviour.** `api/app.py` only puts the routers together; the Houston routes are in `api/houston_routes.py`. Copies of the haversine, the ruling-column renames and the frontend fetch code are now one function each (`lib/http.ts` on the frontend). The OpenAPI document is the same before and after. Notes: [`docs/learning/06-architecture.md`](docs/learning/06-architecture.md).
- Not yet built: the SSURGO `corsteel`/`corcon` field request to Mireye.
- Not yet done: deployment to a public URL (no Fly/Render/Vercel config exists yet, though the Postgres port removes the main blocker — the board and API only run locally so far).

## What we cannot know

See design spec §10. In short: SSURGO is dominant-component and reconnaissance-scale; `Urban land` means no answer, not low risk. Native soil is a proxy for trench backfill. No pipe material or age without a further GIS join. Moisture is city-wide, not per-segment — it modulates *when*, soil discriminates *where*. Labels are escalation/recurrence proxies, not utility repair records.

## License

Copyright (C) 2026 Vidit Arora, Rudransh Singh Rathore and Ishansh Sharma.

The code in this repository is licensed under the GNU General Public License v3.0 (GPL-3.0-only). See [`LICENSE`](LICENSE). All three authors agreed to this license.

The license covers the code only. It does not cover third-party data, which keeps its own terms:

- Location values in the test fixtures, the saved-run fixture and `docs/report/data/` were fetched through the [Mireye](https://mireye.com) API. They come from public sources: USDA soil survey (SSURGO), USGS (elevation, karst, water data), US Census, EPA water systems, the US Drought Monitor and Overture Maps. Mireye's [terms](https://mireye.com/terms) apply to them.
- Houston 311 data: City of Houston open data. NYC 311 data: NYC Open Data.
- Street geometry: © OpenStreetMap contributors (ODbL), from the Geofabrik Texas extract. Map tiles: OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors. Overture Maps data: © Overture Maps Foundation.
- Rain data: NOAA NCEI.
