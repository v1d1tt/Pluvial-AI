# Slice 3: backtest and R report

## What was built

The hackathon measured the 311 cascade on data that was lost with a
teammate's database. This slice measures it again, at $0:

- `rebuild-data` rebuilds the free Houston data from scratch: it downloads
  the 2026 Houston 311 extract and the Geofabrik Texas OSM file (resuming
  if the connection drops), parses and snaps complaints to streets, copies
  them into Postgres, syncs NOAA NCEI rain and the weekly USDM drought
  class, and prints row counts.
- `profile-backtest-cases` picks the backtest cases and fetches one Mireye
  profile per case's street segment (prints a free quote first; needs
  `--confirm` to spend).
- `backtest` runs the Triage → Investigator → Skeptic → Adjudicator cascade
  on Gemini for each case, saves a checkpoint line per case, and writes
  JSON and CSV results to `docs/report/data/`.
- `negative-control --run-full` runs the same cascade on 10 NYC points,
  where soil data is mostly missing, to test the soil honesty gate.
- `docs/report/backtest.qmd` is an R + Quarto report: precision, recall,
  exact confidence intervals, a test against chance, a comparison with the
  hackathon numbers, the soil gate, and error analysis. It renders to
  `docs/report/backtest.md`. CI renders it again and fails if the result
  differs from the committed file.

## Results (2026-12-16 run)

Full report: [docs/report/backtest.md](../report/backtest.md).

- Data: 371,385 rows in the 2026 Houston 311 extract; 89,828
  water, sewer and drainage complaints, 89,400 snapped to 168,806 street
  segments; 546 days of rain, 318 with a USDM class.
- Mireye: 60 lookups (50 Houston case segments, 10 NYC points), inside the
  owner's approval of 60. 13 of the 50 Houston segments have usable soil.
- Gemini (gemini-3.5-flash-lite, free tier): about 40 seconds a case, no
  daily limit hit. 47 of 50 cases scored; 3 failed (2 hit the agent's
  10-turn limit, 1 kept getting "high demand" 503s after a retry).
- Houston: 0 true positives, 2 false positives, 21 missed escalations, 24
  true negatives. Precision 0% (95% CI 0% to 84%), recall 0% (95% CI 0%
  to 16%). The hackathon's recall (30.6%) is significantly higher (Fisher
  p = 0.005), but the test changed too (model, cases, time leak fixed).
- Triage discarded 28 of 47 cases, 12 of them real escalations, so the
  Triage rule is the first place to look for recall. If `monitor` counted
  as a flag, recall would be 20%.
- Soil gate: 0 gate failures in 36 Houston soil-unusable cases and in 10
  NYC cases (exact upper bound on the NYC failure rate: 30.8%).

**Checked by a mutation pass:** removing the `as_of` bound in
`neighbourhood_complaints`, the one-case-per-segment rule in
`sample_cases`, or the checkpoint skip in `run_backtest` each makes a test
in `tests/test_backtest.py` fail.

## How the code flows

**Data rebuild** (`backend/pluvial/ingest/rebuild.py: rebuild`)

`download()` (HEAD for the size, then a GET with `Range` to resume) →
`houston_311.ingest_all()` (DuckDB) → `osm_pbf.run()` (streets, snapping) →
`sync_duckdb_to_postgres()` → `moisture_sync.sync(usdm_fips="48201")`
(NCEI days + `usdm.county_weekly_classes()`) → `dal.data_row_counts()`.

**Case selection** (`eval/backtest.py: sample_cases`, or `pinned_cases`
when `docs/report/data/backtest_cases_2026-07-15.txt` exists)

All complaints in the 30 days before 2026-07-15 that sit on a street
segment → sort by case number → shuffle with a fixed seed → keep the first
complaint per segment until there are 50 → `label_case()` looks at the 30
days after each complaint: an escalating case type or any other complaint
on the same segment makes the label positive.

**A backtest run** (`eval/backtest.py: run_backtest`)

For each case: skip it if its case number is in the checkpoint →
`CascadeContext(frozen_at=<the complaint's own time>)` →
`agents/cascade.py: run_cascade()` → the tools in `agents/tools.py` pass
`ctx.frozen_at` to `dal.neighbourhood_complaints(as_of=...)`,
`dal.recent_verdicts(as_of=...)` and `dal.precedent_search(as_of=...)` →
the row (label, disposition, soil metrics, full reasoning) is appended to
the checkpoint. A rerun tries provider errors (503, timeouts) again. A 429 from the model (daily limit) raises
`DailyLimitReached`; running the same command again resumes. Then
`score_results()` → `write_outputs()` → `publish_verdicts()` writes the
verdicts to the board after the run, never during it.

**The report** (`docs/report/backtest.qmd`)

Reads the CSVs with base R → `binom.test()` gives Clopper-Pearson exact
intervals and the test against the prevalence → `fisher.test()` compares
with the hackathon's 2x2 counts → `replicate()` + `sample()` bootstrap the
F1 interval → `knitr::kable()` prints tables.

## Why each choice

| Part | Choice | Why |
|---|---|---|
| Cases | seeded random sample, one per segment, 30 days before T | One Mireye lookup per case (the free tier is 500 a month); one case per street so two cases never share a label; the seed makes the run repeatable and resumable. |
| Time rule | each case frozen at its own complaint time | The label window starts at the complaint. Freezing all cases at T would let an early case see complaints from its own label window. |
| 311 data | 2026 YTD extract only | T is 2026-07-15 (the hackathon's date); the 2026 file covers the 30 days before and the 30 days after every case. |
| Drought | USDM county statistics (Harris County, weekly) | The point service gives only today's map; a backtest needs the class of the complaint's week. |
| Statistics | R, base `stats` only | Exact intervals and tests for small n, with no package beyond knitr and rmarkdown (what Quarto needs). Owner rule: R for evaluation only, never training. |
| Report format | Quarto `gfm` | GitHub shows Markdown in the browser; HTML would only download. |
| CI | render in CI and `git diff --exit-code` the Markdown | Proves the committed report comes from the committed data, with no keys. R 4.6.2 and Quarto 1.11.9 are pinned to the versions on the owner's Mac, so the output is the same. |

Versions: R 4.6.2, Quarto 1.11.9, knitr 1.52, rmarkdown 2.32,
r-lib/actions 2.14.1, quarto-actions 2.2.0, httpx (MockTransport in the
tests), DuckDB, osmium, openai-agents 0.27.0.

## Found on the way

- **A time leak in the hackathon backtest.** `dal.neighbourhood_complaints`
  counted `days` back from *now*. The hackathon froze at 2026-07-15 and ran
  in late August, so a 30-day lookback showed complaints from about
  2026-07-25 onwards: inside the label window of every case near T, and the
  very repeat complaints the label counts. `recent_verdicts` and the
  `precedent_search` tool had no time filter either. All three now take
  `as_of`.
- **The city's 311 page no longer links the yearly files**, and its 2022
  link returns 404. The files are still on `hfdapp.houstontx.gov` under the
  name `...-YTD-compressed-<year>.txt` (2025 returns 404). The server
  resets long downloads (seen at 165 of 296 MB), so `download()` retries
  with `Range` from where it stopped.
- **A resumed download can join two different files.** The city rewrites
  the 2026 file during the day, and Geofabrik's `texas-latest` points at a
  new file each day. A plain `Range` resume once joined the morning's first
  165 MB to the afternoon's rest. `download()` now saves the ETag (or
  Last-Modified) when it starts and resumes with `If-Range`: a changed
  file comes back whole (200) and is written from the start.
- **311 times were stored in the Mac's time zone.** The extract's "Created
  Date Local" has no offset, so Postgres read it in the session's zone
  (Asia/Kolkata): every complaint was 10.5 to 11.5 hours off. Labels did
  not change (every time moved the same way), but dates, the moisture day
  and the window edges did. Fix: the times leave DuckDB tagged
  `America/Chicago`, a date like `2026-07-15` means Houston midnight, and
  the moisture tool asks for the case's Houston calendar day. A test sets
  the session to Asia/Kolkata and checks the stored UTC instant.
- **A seeded shuffle is not stable when its input changes.** After the
  time fix, the same seed drew 49 different cases: `random.shuffle` of a
  list one item longer gives a different order. Each new case would cost a
  Mireye lookup, so the published 50 cases are pinned in
  `docs/report/data/backtest_cases_2026-07-15.txt`. A sampler that ranks
  each case by a hash of (seed, case number) would not have this problem.
- **The old USDM URL answers HTTP 200 with an error body** (`"Invalid
  URL"`), so code that only checked the status read it as "no drought".
  The new code raises on an ArcGIS error body.
- **The Mireye quote takes at most 25 locations.**
- **Gemini's free tier answers "high demand" (503) at times.** A rerun
  retries provider errors (503, timeouts, connection errors) but keeps
  model failures such as too many turns, which are part of the result.
- **NYC's 311 API timed out** on a sorted query over the whole table; a
  60-day date bound brings it to about 25 seconds.
- **R's `nzchar(NA)` is TRUE.** An all-empty `error` column reads back as
  NA, and the first draft of the report counted every NYC case as an error.

## Interview questions

**Why not just compare your precision with the hackathon's 78.6%?**
Because the test changed: model, case sample, data date, and the time-leak
fix. The report shows both with exact 95% intervals and a Fisher test, and
says a difference cannot be put on the model alone. With about 50 cases a
side, the intervals are 30 or more points wide.

**What is a temporal leak in a backtest, and how did you find it?**
Using information at prediction time that did not exist yet. I traced
every tool the agents can call back to its SQL and checked each for an
upper time bound. One counted back from `now()`, so a July case saw
August complaints. The fix passes the case's own time to every query, and
a test checks that a later complaint is never returned.

**Why Clopper-Pearson intervals and not mean ± 1.96 SE?**
At n of 10 to 50 and rates near 0 or 1 the normal approximation can give
bounds below 0 or above 1 and too-narrow intervals. Clopper-Pearson is
exact (inverts the binomial test), so it is conservative and always valid.
For 0 failures in 10 NYC cases it still gives an upper bound of 30.8%,
which says how little 10 cases prove.
