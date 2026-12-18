# Pluvial-AI upgrade PRD

Status: draft for owner approval, 2026-12-16 (second version: local only). Inputs: [AUDIT.md](AUDIT.md), [STACK-RESEARCH.md](STACK-RESEARCH.md) and the owner's interview answers. No app code is written before this PRD is approved.

## 1. Background

Pluvial-AI won 1st prize as a team of 3 at the AIMS x Mireye hackathon. The user types a US address; the app samples 9 points around it, fetches ground data from Mireye, and three adversarial agent cascades (foundation, service lines, subsidence) argue over it, with each claim tied to a sampled point on a map. A Houston 311 board measures the reasoning against real complaint escalations.

At the hackathon it ran on a laptop with company-paid OpenAI credits, a 25,000-credit-a-month Mireye plan and a Neon database in a teammate's account. All three are gone. The winning code is kept at tag `hackathon-v1`.

## 2. Goals

1. The owner can start the whole app on his Mac with one command, and show it at any time.
2. A live analysis works at $0: Mireye free tier and Gemini free tier, with the owner's keys.
3. Every live run is saved and can be replayed, so a demo still works when a service or the internet fails.
4. Mireye spend can never pass the free lookups by accident.
5. The reasoning quality is measured again (Gemini against the old gpt-4o numbers), with an honest R report.
6. The README, About box, profile README and LinkedIn text tell the truth.

## 3. Non-goals

- No deployment and no public site (owner's choice). The app listens on localhost only.
- No user accounts.
- No paid plan of any service.
- No public data sources: Mireye stays the only ground-data source (own use fits Mireye's self-serve terms).
- No claim of which hackathon parts the owner built: the hackathon is described as a team result.
- No model training.

## 4. Stories

- **Owner, before a demo.** Runs `./demo.sh`. The script checks Postgres, uv, Node and the keys, tells in plain words what is missing, starts everything and opens the browser. Ctrl+C stops it all.
- **Owner, live demo.** Types an address, sees the 9-point plan and the number of Mireye lookups it will use (and how many are left this month), confirms, and the agents argue on screen.
- **Owner, when live fails.** Opens the saved-runs list and plays a past run. It looks the same as a live run, with a "Saved run" label, date and model.
- **Owner, follow-up questions.** Asks the chat "why was this point vetoed?" after a live run.
- **Owner, evaluation.** Runs the Houston backtest and opens the R report.

## 5. Stack

| Part | AI default | Options | Pick | Reason |
|---|---|---|---|---|
| Backend | Node + Express | keep FastAPI, rewrite | Keep FastAPI (Python, uv) | Working code with 105 tests; a rewrite adds risk |
| Frontend | Next.js | keep Next.js + MapLibre, rewrite | Keep Next.js + MapLibre | Working UI; changes come from the UI step |
| Agents | OpenAI SDK + LangChain | OpenAI Agents SDK, PydanticAI 2.x | OpenAI Agents SDK pinned 0.27.x, Chat Completions mode, provider base URL and model in `.env`, tracing off | Already in the code; PydanticAI is the fallback if Gemini typed output is flaky |
| Model | gpt-4o | Gemini free tier, OpenRouter free, local Ollama | Gemini on the Google AI Studio free tier | $0; tools and structured output supported (beta) |
| Ground data | - | Mireye, public sources | Mireye free tier, owner's key | No new integrations; 500 free lookups a month is about 55 addresses |
| Database | Supabase | Docker Postgres, Homebrew Postgres, SQLite | Homebrew Postgres | Owner's choice: no Docker; the code already targets Postgres |
| Start | docker compose | Compose, script + Docker DB, script + Homebrew | `./demo.sh` | One command, fast start, readable checks |
| Evaluation | Python notebook | Python, R + Quarto | Python runs the backtest; R + Quarto makes the report | Real statistics with intervals, and R for the owner's profile |
| Tests and CI | Jest | pytest, Vitest, Playwright | pytest, Vitest, Playwright on GitHub Actions; required check; Dependabot auto-merge for patch and minor | The owner's standard; CI runs with recorded data, no keys |

## 6. Features

### F1. One-command start (`./demo.sh`)
- Checks: Homebrew Postgres installed and running, uv, Node, `backend/.env` with `MIREYE_API_KEY_1` and the Gemini key. Each missing item prints one plain line with the fix command.
- First run: creates the database, applies the schema (already automatic in `dal.init_db()`), installs packages.
- Starts the backend on 127.0.0.1:8811 and the frontend on localhost:3000, opens the browser, and stops both on Ctrl+C.
- `./demo.sh --check` runs the checks only.

### F2. Model setup for Gemini
- `.env` holds `LLM_BASE_URL`, `LLM_API_KEY` and model names per role (triage, reasoning, orchestrator). Defaults point at Google AI Studio's OpenAI-compatible endpoint.
- All agents use one `AsyncOpenAI` client in Chat Completions mode, tracing off.
- A model check (one tool call + one typed answer) runs in `./demo.sh --check` and before a live run.
- If a model fails mid-run, the ruling is `unresolved` with the reason. No invented answers.

### F3. Mireye spend guard
- Remove the old `credits` parser (`_extract_credits` and the "fields x locations" fallbacks). The new quote is USD and always $0.00 inside the free tier.
- Count Mireye locations per UTC month in Postgres (one row per fetch: time, locations, purpose). Refuse a fetch that would pass a limit in `.env` (default 450, under the 500 free).
- The plan screen shows "uses 9 lookups, N left this month".
- Handle Mireye's `free_lookups_exhausted` refusal with a clear message.
- The regional search keeps its own ceiling and also counts against the monthly limit.

### F4. Point cache
- Cache Mireye values per point (rounded coordinates) in Postgres with `fetched_at`, using each field's `ttl_seconds` from `/v1/meta/fields` (soil one year, drought shorter). A cached point uses no lookup.
- The UI shows "fetched on <date>" per value.
- Geocoding (Nominatim) results are cached too, and the client keeps one request a second (to be checked against the Nominatim policy in the slice).

### F5. Saved runs and replay
- Every live run saves its full event stream with time offsets, the plan, the points and the rulings.
- A saved-runs list; the player feeds the same event reducer the live screen uses. Controls: play, pause, restart, speed.
- Replays work with no internet and no keys.
- Export a run to a JSON file (for the demo video and for tests).

### F6. Houston 311 evaluation board
- A script rebuilds the free data: Houston 311 extracts, Geofabrik Texas OSM, NOAA and USDM sync (as in the old README). Check the USDM URL in `usdm.py` (it returned an error in research).
- Mireye profiles only the segments the backtest needs (about 50), inside the monthly limit.
- The board pages (`/board`, `/lookup`, `/case/{id}`) work again locally.

### F7. Evaluation and R report
- Python runs the backtest (same 50 cases, same 30-day label window, NYC negative control) with Gemini, and writes JSON and CSV results.
- R + Quarto reports precision, recall and the soil gate, with confidence intervals, against the old gpt-4o numbers (78.6% precision, 30.6% recall, n=50). The report says the model and the data date changed.
- The rendered report is committed (HTML or Markdown) and linked from the README.

### F8. UI upgrade
- Scope chosen by the owner from 2-4 rendered sketches plus a plain baseline, before any UI code.
- Must include: saved-runs list and player, lookups-left counter, "fetched on" labels, "lookups" instead of "credits", and a clear live/saved label.
- Visual feedback with `agentation` in dev mode.

### F9. Docs and finish
- README for a recruiter: what it does, demo video, how it works, stack, "run it locally" with `./demo.sh`, results with the R report, limits, team credit ("built as a team of 3 at the AIMS x Mireye hackathon; upgraded by Vidit Arora").
- Demo video: reuse the old one or record a new one, decided at the finish.
- GitHub About with topics (no live link); profile README project block and stack line; LinkedIn Projects text check.
- License: decided at the finish (3 authors; no license by default).

## 7. API endpoints and security

Local only: the backend binds to 127.0.0.1 and CORS allows only `http://localhost:3000`. The full table goes to `docs/security/endpoints.md` in the first slice that touches the API.

| Endpoint | Change | Notes |
|---|---|---|
| `GET /healthz` | keep | used by `./demo.sh` |
| `POST /analyze/plan` | change | spends nothing; returns the plan and lookups needed / left |
| `POST /analyze/run` | change | the only path that fetches; monthly limit; streams over fetch |
| `GET /analyze/run` | remove | spends on GET |
| `GET /analyze/{id}` | keep | returns a DTO |
| `GET /runs`, `GET /runs/{id}` | new | saved-runs list and one run's events |
| `POST /chat`, `POST /chat/confirm` | keep | spending tools quote and stop; confirm counts against the limit |
| `GET /chat/confirm` | remove | state change on GET |
| `POST /reprofile/{id}` | removed in the stage 10 review | an admin route with no caller; a cross-site page could spend lookups through it |
| `GET /queue`, `/segments/{id}`, `/lookup`, `/stats`, `/verdicts`, `/verdicts/{id}` | keep | Houston board, read-only |

Other rules: keys only in `backend/.env` (git-ignored), never in logs or the frontend bundle (tested); input length caps on address and chat; parameterized SQL only (check); no stack traces in responses; secret scanning on the repo; `pip-audit` and `npm audit` in CI; prompt-injection screen on chat input and on text fields from Mireye.

## 8. Owner-only steps

1. Install Postgres with Homebrew (exact command checked and given in the first slice).
2. Create a Google AI Studio key and put it in `backend/.env`; check the free-tier limits in the AI Studio dashboard.
3. Approve the UI direction and the demo video.

## 9. Deployments to retire or keep

None. The project was never deployed and will not be. The old Neon database belongs to a teammate and is not touched.

## 10. Done means

- `./demo.sh` starts the app from a fresh clone on the owner's Mac, after the owner steps, with clear messages for anything missing.
- A live run works with Mireye and Gemini at $0, and the monthly lookup limit is enforced (tested).
- Saved runs replay with no internet and no keys.
- The backtest has run on Gemini; the R report is committed and linked.
- The Houston board works locally.
- CI green and required on `main`; Dependabot auto-merge on.
- README, About, profile README and LinkedIn text updated; demo video in the README.

## 11. Risks

| Risk | Plan |
|---|---|
| Gemini typed output fails with the Agents SDK | Model check + one repair; fall back to PydanticAI |
| Gemini free-tier limits too low for a full run or the backtest | Check the dashboard; spread the backtest over days; saved runs for demos |
| 500 free Mireye lookups run out | Monthly limit at 450, point cache, saved runs |
| Mireye pricing or API changes again | The spend guard counts locations itself and stops on `free_lookups_exhausted` |
| Homebrew Postgres version differs from the schema needs | `./demo.sh --check` prints the version; schema tested in CI on the same major version |
| New numbers worse than the hackathon numbers | Report them honestly, with the reasons |

## 12. Open questions

1. Rename the default branch `vidit` to `main` before the slices? Recommended: yes.
2. Which addresses to save as demo runs (decided with real data in the saved-runs slice)?
