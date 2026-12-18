"""The Houston backtest: case sampling, labels, the time rule (no case sees
anything after its own complaint), resume after the daily model limit, the
result files the R report reads, and publishing verdicts to the board."""
from __future__ import annotations

import csv
import json
import asyncio
from datetime import datetime, timezone

import httpx
import openai
import pytest

from pluvial.agents.models import CitedClaim, InvestigatorOutput, SkepticOutput, TriageOutput, Verdict
from pluvial.eval import backtest as bt
from pluvial.memory import dal
from pluvial.mireye.client import MireyeAccount

T = "2026-07-15"
ESC = ["Major Water Leak", "Water Main Valve"]


def _complaint(case, seg, ctype, created):
    return (case, seg, ctype, "t", "Routed", 29.76, -95.37, created, None)


@pytest.fixture()
def corpus(db):
    """Segments 1-6. Inside the 30-day window before T: one case on each of
    segments 1-5 (segment 1 twice). Before the window: segment 6. After T:
    segment 5's follow-up and a Major Water Leak on segment 2."""
    dal.upsert_segment_stubs_bulk(db, [(i, f"St {i}", "residential", 29.7 + i / 100, -95.4) for i in range(1, 7)])
    dal.upsert_complaints_bulk(db, [
        _complaint("A1", 1, "Water Leak", "2026-06-20 10:00:00"),
        _complaint("A2", 1, "Water Leak", "2026-06-25 10:00:00"),  # repeat on 1, inside the label window of A1
        _complaint("B1", 2, "Water Leak", "2026-07-10 10:00:00"),
        _complaint("C1", 3, "Water Service", "2026-07-01 10:00:00"),
        _complaint("D1", 4, "Sewer Wastewater", "2026-06-17 10:00:00"),
        _complaint("E1", 5, "Water Leak", "2026-07-14 09:00:00"),
        _complaint("OLD", 6, "Water Leak", "2026-05-01 10:00:00"),  # before the window
        _complaint("E2", 5, "Water Leak", "2026-07-20 09:00:00"),  # after T: E1's repeat
        _complaint("B2", 2, "Major Water Leak", "2026-07-25 10:00:00"),  # after T: B1's escalation
    ])
    db.commit()
    return db


def test_sample_takes_one_case_per_segment_inside_the_window(corpus):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)

    segs = [c.segment_id for c in cases]
    assert sorted(segs) == [1, 2, 3, 4, 5]  # segment 6 is before the window
    start = datetime(2026, 6, 15, tzinfo=timezone.utc)
    end = datetime(2026, 7, 15, tzinfo=timezone.utc)
    assert all(start <= c.created_at <= end for c in cases)


def test_sample_is_repeatable_and_capped(corpus):
    a = bt.sample_cases(corpus, T, n=3, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    b = bt.sample_cases(corpus, T, n=3, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    assert [c.case_numbers for c in a] == [c.case_numbers for c in b]
    assert len(a) == 3


def test_labels_come_from_the_window_after_each_complaint(corpus):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    by_seg = {c.segment_id: c for c in cases}

    assert by_seg[2].label_reason == "escalation"  # B2 is a Major Water Leak 15 days later
    assert by_seg[5].label_reason == "repeat"      # E2, after T but inside E1's window
    assert by_seg[3].label_reason == "none"
    assert by_seg[3].label == "no_failure"
    assert by_seg[2].label == by_seg[5].label == "confirmed_failure"
    if by_seg[1].case_numbers == ["A1"]:
        assert by_seg[1].label_reason == "repeat"  # A2 five days later


def test_neighbourhood_query_never_shows_complaints_after_as_of(corpus):
    """The leak: the window used to run back from today, so a case frozen in
    July saw November complaints, the same ones its label counts."""
    seen = dal.neighbourhood_complaints(corpus, 5, days=30, as_of="2026-07-14 09:00:00", exclude_case="E1")
    assert seen == []
    seen = dal.neighbourhood_complaints(corpus, 1, days=30, as_of="2026-06-26 00:00:00")
    assert {r["case_number"] for r in seen} == {"A1", "A2"}


def test_recent_verdicts_hide_verdicts_decided_later(corpus):
    dal.record_verdict(corpus, dal.VerdictRecord(
        segment_id=1, case_numbers=["X"], disposition="inspect", priority="high", reasoning={},
        cited_evidence=[], rejected_counter_argument=None, invalidation_condition=None, agent_version="v0",
    ))
    corpus.commit()
    assert len(dal.recent_verdicts(corpus, 1)) == 1
    assert dal.recent_verdicts(corpus, 1, as_of="2026-07-01 00:00:00") == []


# --- running the cascade -------------------------------------------------------

def _verdict(disposition="inspect", field="complaint_history"):
    return Verdict(
        disposition=disposition, priority="high",
        decisive_evidence=[CitedClaim(field=field, value="v", interpretation="i")],
        rejected_counter_argument="r", explanation="e",
    )


def _fake_cascade(seen_frozen_at, verdicts):
    """Stands in for the model: records the time each case was judged at."""
    async def fake(con, ctx, complaint_summary, dossier_summary, ablation=None, triage_facts=None):
        case = json.loads(complaint_summary)
        seen_frozen_at[case["case_number"]] = ctx.frozen_at
        v = verdicts.get(case["case_number"], _verdict("close"))
        if isinstance(v, Exception):
            raise v
        inv = InvestigatorOutput(
            claims=[CitedClaim(field="soil_shrink_swell_class", value="High", interpretation="i")],
            argument="a", signals_referenced=[],
        )
        skep = SkepticOutput(claims=[], argument="a", soil_claim_vetoed=True)
        return TriageOutput(decision="promote", reason="r"), v, inv, skep
    return fake


def _rate_limit():
    resp = httpx.Response(429, request=httpx.Request("POST", "https://example.test/v1/chat/completions"))
    return openai.RateLimitError("quota exceeded for the day", response=resp, body=None)


ACCOUNT = MireyeAccount(label="test", api_key="test-key-not-real")


def test_each_case_is_judged_at_its_own_time_and_scored(corpus, monkeypatch, tmp_path):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    seen = {}
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade(seen, {
        "B1": _verdict("dispatch", field="soil_shrink_swell_class"),  # true positive, soil cited
        "C1": _verdict("inspect"),                                    # false positive
    }))

    result = asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, checkpoint=tmp_path / "cp.jsonl", log=lambda _: None))

    for c in cases:
        assert seen[c.case_numbers[0]] == c.created_at.isoformat()
    assert (result["true_positive"], result["false_positive"]) == (1, 1)
    assert result["n"] == 5 and result["n_errors"] == 0
    rows = {r["case_number"]: r for r in result["results"]}
    assert rows["B1"]["verdict_soil_cited"] is True
    assert rows["C1"]["verdict_soil_cited"] is False
    assert rows["C1"]["investigator_soil_claim"] is True and rows["C1"]["soil_claim_vetoed"] is True


def test_daily_limit_stops_the_run_and_a_rerun_resumes(corpus, monkeypatch, tmp_path):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    third = cases[2].case_numbers[0]
    cp = tmp_path / "cp.jsonl"
    seen = {}
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade(seen, {third: _rate_limit()}))

    with pytest.raises(bt.DailyLimitReached):
        asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, checkpoint=cp, log=lambda _: None))
    assert len(cp.read_text().splitlines()) == 2  # the two finished cases are saved

    seen.clear()
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade(seen, {}))
    result = asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, checkpoint=cp, log=lambda _: None))
    assert len(seen) == 3  # only the cases not in the checkpoint ran again
    assert result["n"] == 5


def test_a_failed_case_is_reported_and_left_out_of_the_score(corpus, monkeypatch):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    bad = cases[0].case_numbers[0]
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade({}, {bad: ValueError("bad JSON from model")}))

    result = asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, log=lambda _: None))

    assert result["n"] == 4 and result["n_errors"] == 1
    row = next(r for r in result["results"] if r["case_number"] == bad)
    assert row["disposition"] == "error" and "bad JSON" in row["error"]


def test_outputs_and_publish(corpus, monkeypatch, tmp_path):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade({}, {"B1": _verdict("dispatch")}))
    result = asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, log=lambda _: None))

    json_path, csv_path = bt.write_outputs(result, {"seed": 7}, tmp_path, "run")
    rows = list(csv.DictReader(csv_path.open()))
    assert len(rows) == 5 and list(rows[0]) == bt.CSV_COLUMNS
    saved = json.loads(json_path.read_text())
    assert saved["summary"]["true_positive"] == 1 and saved["config"] == {"seed": 7}
    assert "verdict" in saved["results"][0]  # full reasoning kept in the JSON, not the CSV
    cfg = list(csv.DictReader((tmp_path / "run_config.csv").open()))
    assert cfg == [{"key": "seed", "value": "7"}]

    assert bt.publish_verdicts(corpus, result["results"], "backtest-test") == 5
    assert bt.publish_verdicts(corpus, result["results"], "backtest-test") == 0  # no duplicates
    v = dal.segment_verdicts(corpus, 2)[0]
    assert str(v["frozen_at"]).startswith("2026-07-10")


def test_soil_field_rule():
    assert bt.is_soil_field("soil_shrink_swell_class")
    assert bt.is_soil_field("soil_drainage_class")
    assert not bt.is_soil_field("soil_map_unit_name")  # the gate itself, cited to say soil is silent
    assert not bt.is_soil_field("soil_usable")
    assert not bt.is_soil_field("complaint_history")


def test_pinned_cases_keep_the_list_order_and_relabel(corpus, tmp_path):
    path = tmp_path / "cases.txt"
    path.write_text("# comment\nE1 5\nB1 2\n")
    cases = bt.pinned_cases(corpus, bt.read_case_list(path), 30, ESC)
    assert [c.case_numbers[0] for c in cases] == ["E1", "B1"]
    assert [c.label_reason for c in cases] == ["repeat", "escalation"]
    with pytest.raises(ValueError, match="not in the database"):
        bt.pinned_cases(corpus, ["NOPE"], 30, ESC)


def test_a_rerun_retries_provider_errors_but_keeps_model_errors(corpus, monkeypatch, tmp_path):
    cases = bt.sample_cases(corpus, T, n=10, seed=7, lookback_days=30, label_window_days=30, escalation_case_types=ESC)
    busy, bad = cases[0].case_numbers[0], cases[1].case_numbers[0]
    resp = httpx.Response(503, request=httpx.Request("POST", "https://example.test/v1/chat/completions"))
    cp = tmp_path / "cp.jsonl"
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade({}, {
        busy: openai.InternalServerError("high demand", response=resp, body=None),
        bad: ValueError("model returned bad JSON"),
    }))
    asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, checkpoint=cp, log=lambda _: None))

    seen = {}
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade(seen, {}))
    result = asyncio.run(bt.run_backtest(corpus, ACCOUNT, cases, checkpoint=cp, log=lambda _: None))
    assert list(seen) == [busy]
    assert result["n_errors"] == 1
