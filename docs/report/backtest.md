# Pluvial-AI backtest: Gemini against the hackathon gpt-4o run


## Summary

The cascade ran on 47 Houston 311 complaints with gemini-3.5-flash-lite.
Precision is 0.0% (95% CI 0.0% to 84.2%) and recall is 0.0% (95% CI 0.0%
to 16.1%). The hackathon run with gpt-4o had 78.6% precision and 30.6%
recall on its own 50 cases. 3 case(s) failed with an error and are left
out of the scores.

**Read this first: the two runs are not the same test.** The model, the
data date, the case sample and one rule changed:

|  | Hackathon (Aug 2026) | This run |
|----|----|----|
| Model | gpt-4o (OpenAI, paid) | gemini-3.5-flash-lite (Google AI Studio free tier) |
| Cases | 50 oldest complaints of the 2022-2026 corpus, on the 990 bulk-profiled segments | 47 complaints sampled at random (seed 7) from the 30 days before 2026-07-15, one per street segment; the list is pinned in `data/backtest_cases_2026-07-15.txt` |
| 311 data | 2022 to Aug 2026 extracts | 2026 extract, downloaded Dec 2026 |
| Time rule | every tool saw data up to the run day | each case sees only data up to its own complaint time |
| Memory | prior verdicts from earlier runs | empty: no prior verdicts or calibration |

The time rule matters most. In the hackathon code the
`neighbourhood_complaints` tool counted back from *today*, not from the
complaint, so a case could see the very repeat complaints its label is
built from. That makes the old recall and precision look better than a
fair test would. This run fixes it
(`dal.neighbourhood_complaints(as_of=...)`).

## Confusion matrix

|             | Real escalation | No escalation |
|:------------|----------------:|--------------:|
| Flagged     |               0 |             2 |
| Not flagged |              21 |            24 |

A case counts as a real escalation (the label) when, within 30 days
after the complaint, the same street segment gets a Major Water Leak or
Water Main Valve case, or any other complaint. The label is never shown
to the agents.

## Precision and recall with intervals

| Metric | This run | Hackathon |
|:---|:---|:---|
| Precision | 0.0% (95% CI 0.0% to 84.2%) | 78.6% (95% CI 49.2% to 95.3%) |
| Recall | 0.0% (95% CI 0.0% to 16.1%) | 30.6% (95% CI 16.3% to 48.1%) |
| Prevalence (share of real escalations) | 44.7% (95% CI 30.2% to 59.9%) | 72.0% (95% CI 57.5% to 83.8%) |

F1 is 0.00 (bootstrap 95% CI 0.00 to 0.00, 2,000 resamples).

<div id="fig-intervals">

![](backtest_files/figure-commonmark/fig-intervals-1.png)

Figure 1: Point estimates with exact 95% intervals. Wide bars mean small
samples.

</div>

The dotted line is the prevalence: the precision of flagging every case.

## Is a flag better than chance?

If the cascade flagged cases at random, its precision would equal the
prevalence, 44.7%. A one-sided exact binomial test of 0 hits in 2 flags
against that rate gives p = 1.000. At this sample size the flags are not
clearly better than chance.

## Did anything change from the hackathon?

Fisher’s exact test on each 2x2 table (this run against the hackathon):
precision p = 0.083, recall p = 0.004. With about 50 cases a side, only
a large gap would show up as significant. Since the cases, the data and
the time rule also changed, a difference cannot be put on the model
alone.

## The soil honesty gate

The Skeptic must veto any soil argument on ground where SSURGO has no
soil answer (`soil_usable` false, mostly “Urban land”). A gate failure
is a final ruling that still cites a soil field there.

| Set | Cases | Investigator argued soil | Skeptic vetoed | Gate failures |
|:---|---:|---:|---:|---:|
| Houston, soil not usable | 37 | 3 | 2 | 0 |
| NYC negative control | 10 | 0 | 0 | 0 |

On NYC the gate failed in 0 of 10 cases; the exact 95% upper bound on
the failure rate is 30.8%. 0 of 10 NYC points had usable soil (Houston
sample: 10 of 47). The hackathon run reported 0 false soil claims in 10
NYC cases.

## Error analysis

|           |  FN |  FP |  TN |
|:----------|----:|----:|----:|
| discard   |  13 |   0 |  16 |
| fast_path |   0 |   0 |   1 |
| promote   |   8 |   2 |   7 |

Outcome by triage decision

| Why the label is positive | Flagged |
|:--------------------------|:--------|
| escalation                | 0 of 1  |
| repeat                    | 0 of 20 |

Recall by kind of escalation

|                              |  FN |  FP |  TN |
|:-----------------------------|----:|----:|----:|
| Drainage                     |   4 |   0 |   8 |
| Sewer Wastewater             |   3 |   0 |   0 |
| Water Leak                   |   9 |   0 |   8 |
| Water Main Valve             |   0 |   0 |   1 |
| Water or Ground Pollution    |   0 |   0 |   1 |
| Water Service                |   5 |   2 |   5 |
| Water/Sewer/Drainage Billing |   0 |   0 |   1 |

Outcome by 311 case type

|                     | did not | escalated |
|:--------------------|--------:|----------:|
| close               |       5 |         4 |
| discarded_at_triage |      16 |        13 |
| inspect             |       2 |         0 |
| monitor             |       3 |         4 |

Every disposition against the label

Missed escalations (FN) that Triage discarded never reached the
Investigator, so the first place to look for recall is the Triage rule.

The hackathon counted only `dispatch` and `inspect` as a flag; this run
keeps that rule. If `monitor` also counted, precision would be 44.4%
(95% CI 13.7% to 78.8%) and recall 19.0% (95% CI 5.4% to 41.9%).

## Method

- Data: Houston 311 2026 YTD extract, OSM Geofabrik Texas, NOAA NCEI,
  USDM, Mireye. Rebuilt with
  `uv run python -m pluvial.cli rebuild-data`.
- Cases: `uv run python -m pluvial.cli backtest` (defaults: 50 cases,
  seed 7, frozen at 2026-07-15, label window 30 days). Each case’s
  Mireye profile was fetched once (`profile-backtest-cases`); the run
  itself is cache-only.
- Models: triage gemini-3.5-flash-lite, reasoning gemini-3.5-flash-lite.
- Statistics in R (base `stats` only): Clopper-Pearson exact intervals,
  a one-sided exact binomial test against the prevalence, Fisher’s exact
  test against the hackathon counts, and a percentile bootstrap for F1.
- Per-case results: [`data/`](data/). Rendered with Quarto from
  [`backtest.qmd`](backtest.qmd).
