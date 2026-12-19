# Pluvial-AI backtest: Gemini against the hackathon gpt-4o run


## Update: the Triage fix (issue \#22)

The Slice 3 run below caught 0 of 21 real escalations. Triage discarded
13 of the 21 before the Investigator saw them.

**Why.** The Triage prompt says it sees the segment’s soil class, the
trigger state and the recent complaint count, and that a recent
complaint on the same segment is a reason to promote. The code gave it
only the segment row: soil and location, with no complaint history and
no trigger state. Most segments have “Low” or unusable soil, so the
model called most complaints routine noise and discarded them. 9 of the
13 discarded escalations already had another complaint on their segment
in the 30 days before; Triage could not know.

**The change.** Triage now gets the facts its prompt names, each bounded
by the case’s own time: the number and types of complaints on the
segment in the 30 days before, the trigger state and USDM class of the
case’s Houston day, and the soil class. Code applies the two parts of
the prompt’s rule that need no judgement: an emergency case type (Major
Water Leak, Water Main Valve) is fast-pathed, and a segment with at
least one complaint in the last 30 days is promoted. The model decides
the rest with the same facts. The 30-day window and the threshold of one
complaint come from the existing prompt and the Investigator’s
`neighbourhood_complaints` tool, not from a search over these cases. The
Investigator, Skeptic and Adjudicator did not change.

**Which cases were used for what.**

- *Tuning set:* the 50 pinned Slice 3 cases
  (`data/backtest_cases_2026-07-15.txt`, complaints from the 30 days
  before 2026-07-15). The diagnosis above was made on these cases, so
  the new score on them is not a fair estimate. Re-run cache-only, with
  0 Mireye lookups.
- *Held-out set:* 50 new cases (`data/backtest_cases_2026-09-15.txt`):
  complaints from the 30 days before 2026-09-15, one per street segment,
  seed 7, and no segment of the tuning set. They were drawn and profiled
  (50 Mireye lookups) after the rule was fixed, and both the old and the
  new Triage were run on them. Only these numbers say how the change
  does on cases it was not shaped on.

| Run | Scored | Errors | TP / FP / FN / TN | Discarded at Triage | Precision | Recall | Recall if monitor counted |
|:---|---:|---:|:---|---:|:---|:---|:---|
| Old Triage, tuning set | 47 | 3 | 0 / 2 / 21 / 24 | 29 | 0.0% (95% CI 0.0% to 84.2%) | 0.0% (95% CI 0.0% to 16.1%) | 19.0% (95% CI 5.4% to 41.9%) |
| New Triage, tuning set | 50 | 0 | 7 / 2 / 15 / 26 | 23 | 77.8% (95% CI 40.0% to 97.2%) | 31.8% (95% CI 13.9% to 54.9%) | 59.1% (95% CI 36.4% to 79.3%) |
| Old Triage, held-out set | 49 | 1 | 5 / 4 / 20 / 20 | 28 | 55.6% (95% CI 21.2% to 86.3%) | 20.0% (95% CI 6.8% to 40.7%) | 24.0% (95% CI 9.4% to 45.1%) |
| New Triage, held-out set | 48 | 2 | 9 / 7 / 14 / 18 | 19 | 56.2% (95% CI 29.9% to 80.2%) | 39.1% (95% CI 19.7% to 61.5%) | 56.5% (95% CI 34.5% to 76.8%) |

On the held-out set the new Triage caught 6 real escalation(s) the old
one missed and missed 1 the old one caught (exact McNemar test on the 23
positives: p = 0.125). 19 of 48 held-out cases were discarded at Triage,
against 28 with the old Triage.

**A baseline with no model.** Flagging every case that had a complaint
on its segment in the 30 days before, with no agents at all, gives
precision 54.2% (95% CI 32.8% to 74.4%) and recall 56.5% (95% CI 34.5%
to 76.8%) on the held-out set. The cascade should be judged against
this, not only against chance. On these cases the baseline catches more
real escalations than the cascade at about the same precision: the
agents after Triage do not yet add value over the complaint-history rule
on this label.

**Does `monitor` count as a flag? No.** `dispatch` and `inspect` send
someone to the street; `monitor` only sets a condition to reopen the
case later. The hackathon used the same rule, and the rule was fixed
before the re-runs, so the headline does not move with the result. The
column “Recall if monitor counted” is there so the reader can see the
effect.

**Does the label measure what the system predicts?** Only in part. The
system is meant to spot the early signs of a water main failure. The
label is positive when, in the 30 days after the complaint, the same
segment gets a Major Water Leak or Water Main Valve case **or any other
complaint of any type**, billing and drainage included. In the tuning
set 20 of the 21 positives are repeats and 1 is an escalation; in the
held-out set 1 of 23 positives are escalations (0 flagged). So the label
mostly measures “this street will be complained about again”, which a
busy street predicts whatever the pipe does. That is also why the
no-model baseline above is a fair bar: the new rule uses the same signal
the label rewards. An escalation-only label would match the goal better,
but at about 1 escalation in 50 cases it cannot be scored with this
sample size. The label is kept as it was, so the runs stay comparable
with each other and with the hackathon.

## The original run (Slice 3)

Everything below describes the Slice 3 run with the old Triage
(`backtest_full_2026-07-15`).

### Summary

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

### Confusion matrix

|             | Real escalation | No escalation |
|:------------|----------------:|--------------:|
| Flagged     |               0 |             2 |
| Not flagged |              21 |            24 |

A case counts as a real escalation (the label) when, within 30 days
after the complaint, the same street segment gets a Major Water Leak or
Water Main Valve case, or any other complaint. The label is never shown
to the agents.

### Precision and recall with intervals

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

### Is a flag better than chance?

If the cascade flagged cases at random, its precision would equal the
prevalence, 44.7%. A one-sided exact binomial test of 0 hits in 2 flags
against that rate gives p = 1.000. At this sample size the flags are not
clearly better than chance.

### Did anything change from the hackathon?

Fisher’s exact test on each 2x2 table (this run against the hackathon):
precision p = 0.083, recall p = 0.004. With about 50 cases a side, only
a large gap would show up as significant. Since the cases, the data and
the time rule also changed, a difference cannot be put on the model
alone.

### The soil honesty gate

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

### Error analysis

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
- Triage fix (issue \#22): tuning set `backtest --run-name triage`
  (cache-only); held-out set
  `profile-backtest-cases --frozen-at 2026-09-15 --confirm` (50 lookups,
  pins the case list), then
  `backtest --frozen-at 2026-09-15 --run-name triage` and
  `backtest --frozen-at 2026-09-15 --ablation no_triage_facts` (the old
  Triage input) on the same cases.
- Models: triage gemini-3.5-flash-lite, reasoning gemini-3.5-flash-lite.
- Statistics in R (base `stats` only): Clopper-Pearson exact intervals,
  a one-sided exact binomial test against the prevalence, Fisher’s exact
  test against the hackathon counts, and a percentile bootstrap for F1.
- Per-case results: [`data/`](data/). Rendered with Quarto from
  [`backtest.qmd`](backtest.qmd).
