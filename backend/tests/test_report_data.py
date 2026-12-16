"""The committed backtest results agree with themselves: the CSV the R report
reads has the same cases as the JSON, and the JSON summary can be rebuilt
from the per-case rows. Catches a hand-edited or half-written result file."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from pluvial.eval.backtest import score_results

DATA = Path(__file__).resolve().parents[2] / "docs" / "report" / "data"
STEM = "backtest_full_2026-07-15"


def test_csv_matches_json_and_summary_is_recomputable():
    saved = json.loads((DATA / f"{STEM}.json").read_text())
    rows = list(csv.DictReader((DATA / f"{STEM}.csv").open()))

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
