# Pluvial-AI

A multi-agent system that judges flood and soil subsidence risk at a US address, and whether a Houston 311 water complaint will escalate.

1st prize (team of 3), AIMS x Mireye hackathon. The hackathon code is kept at tag [`hackathon-v1`](https://github.com/v1d1tt/Pluvial-AI/tree/hackathon-v1). This repository is the upgraded version: it runs on a laptop at $0, saves and replays its runs, and measures its own reasoning against real data.

https://github.com/user-attachments/assets/34981716-f9a2-475e-a1a9-e310987d17fa

## What it does

You type a US address. The app plans nine sample points around it, fetches ground data for them from Mireye (soil, karst, drainage, water systems, river gauges), and runs three adversarial agent cascades on the data. They judge foundation risk, service line risk and subsidence risk. Each claim an agent makes cites the sampled point it read, so the map shows which point supports which claim. Each ruling is `high`, `elevated`, `low` or `unresolved`.

A second part, the Houston 311 board, scores the same reasoning against 395,783 real water, sewer and drainage complaints. It asks whether the cascade flagged the complaints that escalated within 30 days.

## Features

Version 1.0.0 is released.

- Address mode: a 9-point plan, a lookup count before any spend, three adversarial cascades whose claims cite sampled points, and a chat agent for follow-up questions.
- Regional search that ranks areas of a metro by ground score before you pick an address.
- Saved runs that replay with no lookup and no model call.
- A Houston 311 board and a backtest with an R report.
- A monthly Mireye lookup limit, a point cache and a one-command start with `./demo.sh`.

## How it works

```
address -> geocode -> 9-point plan -> lookups needed / left   (spends nothing)
                                         | you confirm
            point cache, then one Mireye batch for the rest -> map paints
                                         |
   Triage -> Investigator <-> Skeptic -> Adjudicator   (once per threat:
                                         |            foundation, service lines, subsidence)
                 ruling: high | elevated | low | unresolved
```

The agents:

- Triage reads the case and decides whether it is worth a full argument.
- The Investigator builds the case for a risk and cites sample points.
- The Skeptic attacks it and can veto a claim.
- The Adjudicator reads both sides and writes the ruling, with the condition that would reopen it.

The agents run on the OpenAI Agents SDK with typed outputs. Their tools read the sampled points (`sampled_profiles`, `sample_detail`, `compare_samples`), the moisture history, the nearest USGS river gauge, the consequence surface (what sits near the point) and past verdicts (`precedent_search`). The Houston cascade also has `dossier_lookup`, `mireye_profile` and `neighbourhood_complaints`. A separate chat agent answers follow-up questions from the evidence already fetched. It can quote more lookups, but only `POST /chat/confirm` spends them, and the agent cannot call that route.

Data sources:

- Mireye, which joins USDA SSURGO soil, USGS karst and elevation, Census, EPA water systems, Overture Maps and USGS river gauges in one call.
- Houston 311 extracts from the City of Houston, with streets from OpenStreetMap (Geofabrik Texas).
- NOAA NCEI rain and the US Drought Monitor, for the moisture trigger.

The soil honesty check. Where SSURGO has no soil answer (`soil_usable` is false, mostly `Urban land`), the Skeptic must veto any argument that uses a soil field, and the ruling is `unresolved` instead of `low`. `low` would read as safe, and the system does not know that. Results of this check are below.

Saved runs and replay. Every live run is saved as it streams: the plan, each event with its time offset, the model and the date. The Saved runs page plays a run back on the same address screen at 1x to 8x speed. The player feeds the recorded events to the same reducer a live run uses. A replay makes no Mireye lookup and no model call, and it needs no internet except for the street tiles behind the map. A run can be exported as JSON.

## Stack

- Backend: Python, FastAPI, uv, psycopg
- Agents: OpenAI Agents SDK (pinned 0.27.x) on the Google Gemini free tier, through its OpenAI-compatible endpoint
- Database: Postgres 18
- Frontend: Next.js 16, React 19, MapLibre with OpenFreeMap tiles
- Evaluation: Python for the backtest, R and Quarto for the report
- Tests and CI: pytest, Vitest, GitHub Actions, Dependabot

## Run it locally

You need a Mac with Homebrew, a free [Mireye](https://mireye.com) key and a free [Google AI Studio](https://aistudio.google.com/apikey) key.

1. Install the tools once:

   ```bash
   brew install postgresql@18 uv node
   brew services start postgresql@18
   ```

2. Put the two keys in `backend/.env`, which git ignores. `./demo.sh` makes the file from `backend/.env.example` on first run. Copy a key, then run the matching line:

   ```bash
   printf 'MIREYE_API_KEY_1=%s\n' "$(pbpaste)" >> backend/.env
   printf 'LLM_API_KEY=%s\n' "$(pbpaste)" >> backend/.env
   ```

3. Start it:

   ```bash
   ./demo.sh
   ```

   This checks Postgres, uv, Node and the keys, and prints one fix line for each missing item. It makes the `pluvial` and `pluvial_test` databases, installs packages, runs a model check, prints this month's Mireye lookups, then starts the backend on port 8811 and the frontend on port 3000 and opens `/address`. Ctrl+C stops both. To run the checks only:

   ```bash
   ./demo.sh --check
   ```

Settings in `backend/.env`:

| Name | Default | Meaning |
|---|---|---|
| `MIREYE_API_KEY_1` | none | Mireye key |
| `LLM_API_KEY` | none | Gemini key |
| `LLM_BASE_URL` | Google AI Studio OpenAI-compatible endpoint | any OpenAI-compatible endpoint |
| `LLM_MODEL_TRIAGE`, `LLM_MODEL_REASONING`, `LLM_MODEL_ORCHESTRATOR` | `gemini-3.5-flash-lite` | model for each role |
| `MIREYE_MONTHLY_LIMIT` | 450 | Mireye lookups allowed per UTC month |
| `DATABASE_URL` | `postgresql://localhost:5432/pluvial` | the local database |

The $0 guards:

- Monthly lookup limit. Mireye's free plan gives 500 lookups a UTC month, counted per location, and has no balance endpoint. Every fetch first reserves its locations in a Postgres ledger, under a lock, and is refused if it would pass `MIREYE_MONTHLY_LIMIT`. One address uses up to 9 lookups, so 450 is about 50 new addresses a month.
- Point cache. Fetched values are cached for as long as Mireye says each field stays valid. A cached point uses no lookup.
- Confirm before spend. `POST /analyze/plan` plans and counts lookups and cannot fetch. `POST /analyze/run` is the only path that fetches, and it needs a `location_id` that only the plan route creates. No GET route fetches.
- Replay. A saved run uses no lookup and no model call.

The same two-step flow works from the command line:

```bash
cd backend
uv run pluvial lookups
uv run pluvial analyze-address "100 W Alamo St, Brenham, TX"
uv run pluvial analyze-address "100 W Alamo St, Brenham, TX" --confirm
```

The first command shows lookups used and left. The second plans and spends nothing. The third fetches and runs.

To rebuild the backtest and its report from free data (about 50 Mireye lookups, then a Gemini run that can take days on the free tier):

```bash
cd backend
uv run python -m pluvial.cli rebuild-data
uv run python -m pluvial.cli profile-backtest-cases --confirm
uv run python -m pluvial.cli backtest
uv run python -m pluvial.cli negative-control --run-full
cd .. && quarto render docs/report/backtest.qmd
```

## Results and limits

The full report is [docs/report/backtest.md](docs/report/backtest.md). It is made in R and Quarto, with exact confidence intervals. CI renders it again from the committed results and fails if the file differs.

Backtest on Gemini (`gemini-3.5-flash-lite`), Houston complaints, one per street segment, sampled at random. A case counts as a real escalation when the same segment gets a Major Water Leak or Water Main Valve case, or any other complaint, within 30 days. The agents never see the label. A flag is a `dispatch` or `inspect` ruling.

The first run, with the original Triage, caught 0 of 21 real escalations. The cause was Triage: its prompt names the street's recent complaints and the moisture state, but the code gave it neither, so it discarded most cases. The final Triage gets those facts and promotes any complaint whose street had another one in the last 30 days. The results below are on 50 held-out cases that played no part in building the fix:

| Run | Precision | Recall |
|---|---|---|
| Original Triage, held-out set (49 scored cases) | 55.6% (95% CI 21.2% to 86.3%) | 20.0% (95% CI 6.8% to 40.7%) |
| Final Triage, held-out set (48 scored cases) | 56.2% (95% CI 29.9% to 80.2%) | 39.1% (95% CI 19.7% to 61.5%) |
| Hackathon run (gpt-4o, own 50 cases, with a time leak) | 78.6% (95% CI 49.2% to 95.3%) | 30.6% (95% CI 16.3% to 48.1%) |

On the held-out cases the final Triage caught 6 escalations the original one missed and lost 1 (exact McNemar p = 0.125). A rule with no model, which flags every complaint whose street had another in the last 30 days, gets 56.5% recall at 54.2% precision on the same cases, so the agents after Triage add no measured gain over it on this label.

The label mostly rewards repeat complaints (22 of 23 positives in the held-out set), which a busy street predicts whatever the pipe does. Fifty cases hold too few true escalations to score a label built on escalations alone.

The drop from the hackathon numbers cannot be put on the model alone. The model, the data date, the case sample and one rule changed together.

- Time leak found. In the hackathon code, the `neighbourhood_complaints` tool counted back from the day of the run, not from the complaint. A case could see the same repeat complaints its label is built from, which made the old precision and recall look better than a fair test. The upgrade fixes this: each case sees only data up to its own complaint time.
- The new run also starts with empty memory, so it has no prior verdicts to learn from.

Soil check. In Houston, 37 of the 47 cases had no usable soil data. The Investigator argued from soil in 3 of them, the Skeptic vetoed 2, and no final ruling cited a soil field where soil was unusable (0 failures). On the NYC negative control, 0 of 10 points had usable soil and the gate failed in 0 of 10 cases. With only 10 cases, the exact 95% upper bound on the failure rate is 30.8%.

Known limits:

- Laptop only. The app listens on localhost, has no sign-in and is not deployed.
- US addresses only, because the soil, water system and Census data are US sources.
- Free tiers. Mireye allows 500 lookups a month. Gemini allows a fixed number of requests a day, and one address run makes about 14 to 30. A daily limit stops the run with Gemini's message, and it resets at midnight Pacific time. A full backtest has to be spread over several days.
- Soil data is SSURGO, a dominant-component survey at reconnaissance scale. Native soil is a proxy for trench backfill. The system has no pipe material or pipe age.
- Moisture is city-wide, not per street.
- Labels are escalation and repeat-complaint proxies, not utility repair records.
- Regional search ranks areas, not addresses. Its score only decides where to spend the next lookup, and every ruling still comes from the cascade.

## Tests and CI

- Backend: 221 pytest tests. They need no keys. They cover the monthly lookup limit (refusal before any request, the UTC month reset, two runs racing for the last lookups), the point cache, saved runs, the removed GET routes, CORS and origin checks, input caps, and keys never showing in logs or errors. One test runs a whole address run through the real routes and the real Agents SDK loop, with a recorded Mireye batch and recorded Gemini replies.
- Frontend: 22 Vitest tests, including a check that a replay gives the same final screen as the live stream.
- Security: every API endpoint has a row in [docs/security/endpoints.md](docs/security/endpoints.md) and a test for each rule in that row.

GitHub Actions runs on every push and pull request:

- Backend: ruff, pytest against a Postgres 18 service, and `pip-audit`.
- Frontend: lint, Vitest, a build with canary keys in the environment, a check that no key appears in the browser bundle, and `npm audit`.
- Report: renders the Quarto report and fails if it differs from the committed file.

Dependabot opens weekly updates. Patch and minor updates merge themselves once CI passes.

```bash
cd backend && uv run ruff check . && uv run pytest -q
cd frontend && npm run lint && npm test && npm run build
```

## Team

Pluvial-AI was built by Vidit Arora, Rudransh Singh Rathore and Ishansh Sharma. It won 1st prize at the AIMS x Mireye hackathon, and the team later upgraded it to run locally at no cost. The hackathon version is at tag `hackathon-v1`.

Third-party data keeps its own terms: Mireye, Houston and NYC open data, OpenStreetMap, OpenFreeMap, Overture Maps and NOAA. See the License section.

## License

Copyright (C) 2026 Vidit Arora, Rudransh Singh Rathore and Ishansh Sharma.

The code in this repository is licensed under the GNU General Public License v3.0 (GPL-3.0-only). See [`LICENSE`](LICENSE). All three authors agreed to this license.

The license covers the code only. It does not cover third-party data, which keeps its own terms:

- Location values in the test fixtures, the saved-run fixture and `docs/report/data/` were fetched through the [Mireye](https://mireye.com) API. They come from public sources: USDA soil survey (SSURGO), USGS (elevation, karst, water data), US Census, EPA water systems, the US Drought Monitor and Overture Maps. Mireye's [terms](https://mireye.com/terms) apply to them.
- Houston 311 data: City of Houston open data. NYC 311 data: NYC Open Data.
- Street geometry: © OpenStreetMap contributors (ODbL), from the Geofabrik Texas extract. Map tiles: OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors. Overture Maps data: © Overture Maps Foundation.
- Rain data: NOAA NCEI.
