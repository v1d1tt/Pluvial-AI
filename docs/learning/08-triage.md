# Triage fix (issue #22)

## What was wrong

The Slice 3 backtest caught 0 of 21 real escalations. Triage discarded 13
of the 21 before any other agent saw them.

The Triage prompt says it sees the segment's soil class, the trigger
state and the recent complaint count, and that a recent complaint on the
same segment is a reason to promote. The code passed only the segment
row (soil and location). With "Low" or unusable soil on most Houston
streets, the model called most complaints routine noise. 9 of the 13
discarded escalations already had another complaint on their segment in
the 30 days before. Triage could not know.

## What changed

- `agents/triage.py: triage_facts()` builds what the prompt names, each
  bounded by the case's own time: complaints on the segment in the 30
  days before (count and types), the trigger state and USDM class of the
  case's Houston day, and the soil class.
- `rule_triage()` decides the two parts of the prompt's rule that need no
  judgement: Major Water Leak and Water Main Valve are fast-pathed; a
  segment with at least one complaint in the last 30 days is promoted.
  The model decides the rest, with the same facts in its input.
- `run_cascade(..., triage_facts=...)` applies the rule first. The
  backtest and the live loop both pass the facts.
- `backtest --ablation no_triage_facts` runs the old input, so the old
  and the new Triage can be scored on the same new cases.
- `backtest --run-name` names the output files; a case list per freeze
  date (`backtest_cases_<date>.txt`) pins a sample, and a fresh sample
  for any date leaves out every tuning segment.

## Results

Full tables: [docs/report/backtest.md](../report/backtest.md).

| Run | Precision | Recall |
|---|---|---|
| Old Triage, tuning set | 0.0% (0 of 2) | 0.0% (0 of 21) |
| New Triage, tuning set | 77.8% (7 of 9) | 31.8% (7 of 22) |
| Old Triage, held-out set | 55.6% (5 of 9) | 20.0% (5 of 25) |
| New Triage, held-out set | 56.2% (9 of 16) | 39.1% (9 of 23) |

- Tuning set: the 50 pinned Slice 3 cases (before 2026-07-15), re-run
  cache-only, 0 Mireye lookups.
- Held-out set: 50 new cases from the 30 days before 2026-09-15, one per
  segment, none on a tuning segment, drawn after the rule was fixed (50
  Mireye lookups; the month went from 69 to 119 of 450).
- Paired on the held-out positives: +6 caught, 1 lost, exact McNemar
  p = 0.125.
- A rule with no model (flag every case with a recent complaint) gets
  56.5% recall at 54.2% precision on the held-out set. The agents after
  Triage do not beat it yet.

## Why each choice

| Part | Choice | Why |
|---|---|---|
| Window and threshold | 30 days, at least 1 complaint | Both come from the existing prompt and the Investigator's `neighbourhood_complaints` default. Not searched over the 47 cases, so there is nothing to overfit. |
| Rule in code | promote and fast-path in code, rest by the model | A rule the model cannot skip beats an instruction it can overlook (the same reason `AddressTriageOutput` has no `discard`). |
| `monitor` as a flag | No | `dispatch` and `inspect` send someone; `monitor` only sets a reopen condition. Same as the hackathon, fixed before the re-runs. The report shows recall with `monitor` too. |
| Held-out window | a later month, no shared segment | A different window tests a later season too, and no label window overlaps the tuning cases. |
| Label | kept as it was | It mostly rewards repeat complaints (20 of 21, 22 of 23 positives), not main failures. An escalation-only label fits the goal better, but 1 escalation in 50 cases cannot be scored. Kept so the runs stay comparable. |

## Found on the way

- **Gemini's free tier is 500 requests a day per model.** A promoted case
  takes about 15 requests, so one 50-case run with the new Triage needs
  about a day of quota. The checkpoint resume made this a wait, not a
  restart.
- **A `sleep` timer on a Mac pauses while the Mac sleeps.** A 16-hour wait
  ran for more than a day. Start the run after the reset instead of
  sleeping until it.
- **`current_trigger_state` with no region picks any region.** The store
  has two moisture series with the same dates, and the query takes the
  first row. Triage and the Investigator's tool share this; worth fixing
  apart.

## Interview questions

**How did you avoid fitting the fix to the test cases?**
The window and threshold came from the existing prompt, not a search. The
fix was then checked on 50 new cases from a later month, on streets that
were not in the tuning set, drawn after the rule was frozen. Both the old
and the new Triage ran on those same cases.

**Is 39% recall good?**
Better than the old 20% on the same cases, but not significant yet (p =
0.125 at 23 positives), and a no-model rule gets 56.5%. The honest claim
is that Triage no longer throws the signal away; the later agents still
have to earn their place.

**What is wrong with the label?**
"Any other complaint in 30 days" mostly measures how busy a street is.
The goal is main failures, but they are about 1 in 50 cases, too few to
score at this sample size.
