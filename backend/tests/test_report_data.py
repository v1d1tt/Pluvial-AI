"""The committed backtest results agree with themselves: the CSV the R report
reads has the same cases as the JSON, and the JSON summary can be rebuilt
from the per-case rows. Catches a hand-edited or half-written result file."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from pluvial.eval.backtest import read_case_list, score_results

DATA = Path(__file__).resolve().parents[2] / "docs" / "report" / "data"
# The Slice 3 run, and the issue #22 runs on the tuning and held-out sets.
STEMS = [
    "backtest_full_2026-07-15",
    "backtest_triage_2026-07-15",
    "backtest_no_triage_facts_2026-09-15",
    "backtest_triage_2026-09-15",
]


@pytest.mark.parametrize("stem", STEMS)
def test_csv_matches_json_and_summary_is_recomputable(stem):
    saved = json.loads((DATA / f"{stem}.json").read_text())
    rows = list(csv.DictReader((DATA / f"{stem}.csv").open()))

    assert [r["case_number"] for r in rows] == [r["case_number"] for r in saved["results"]]
    for row, full in zip(rows, saved["results"]):
        assert row["label"] == full["label"]
        assert row["flagged"] == ("" if full.get("flagged") is None else str(full["flagged"]))

    rescored = {k: v for k, v in score_results(saved["results"]).items() if k != "results"}
    assert rescored == saved["summary"]


def test_negative_control_files_agree():
    saved = json.loads((DATA / "negative_control_nyc.json").read_text())
    rows = list(csv.DictReader((DATA / "negative_control_nyc.csv").open()))
    assert len(rows) == len(saved["results"])
    assert sum(r["gate_failure"] == "True" for r in rows) == saved["n_gate_failures"]


def test_held_out_cases_share_no_segment_with_the_tuning_set():
    def segments(name):
        return {line.split()[1] for line in (DATA / name).read_text().splitlines()
                if line.strip() and not line.startswith("#")}
    tuning, held = "backtest_cases_2026-07-15.txt", "backtest_cases_2026-09-15.txt"
    assert len(read_case_list(DATA / held)) == 50
    assert not segments(tuning) & segments(held)
