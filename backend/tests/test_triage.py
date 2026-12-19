"""The Triage rule (issue #22): Triage sees the complaint history and the
trigger state its prompt promises, bounded by the case's own time; an
emergency case type is fast-pathed and a recent complaint on the segment
is promoted by code, without asking the model."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from pluvial.agents import cascade
from pluvial.agents.models import InvestigatorOutput, SkepticOutput, TriageOutput, Verdict, CitedClaim
from pluvial.agents.triage import rule_triage, triage_facts
from pluvial.eval import backtest as bt
from pluvial.memory import dal
from pluvial.mireye.client import MireyeAccount


def _complaint(case, seg, ctype, created):
    return (case, seg, ctype, "t", "Routed", 29.76, -95.37, created, None)


@pytest.fixture()
def corpus(db):
    """Segment 1: complaints on 06-20, 06-25 (the judged one), 07-01 (later).
    Segment 2: one complaint. Moisture: drying up to 06-25, rewetting after."""
    dal.upsert_segment_stubs_bulk(db, [(i, f"St {i}", "residential", 29.7 + i / 100, -95.4) for i in (1, 2)])
    dal.upsert_complaints_bulk(db, [
        _complaint("A0", 1, "Sewer Wastewater", "2026-05-01 10:00:00-05:00"),  # more than 30 days before A2
        _complaint("A1", 1, "Water Leak", "2026-06-20 10:00:00-05:00"),
        _complaint("A2", 1, "Water Leak", "2026-06-25 10:00:00-05:00"),
        _complaint("A3", 1, "Water Leak", "2026-07-01 10:00:00-05:00"),  # after A2: never visible to A2
        _complaint("B1", 2, "Water Service", "2026-06-25 10:00:00-05:00"),
    ])
    dal.upsert_moisture_day(db, "2026-06-25", "S", 0.0, 35.0, 1, 2, 3, "drying", "D1", region_key=dal.HOUSTON_REGION_KEY)
    dal.upsert_moisture_day(db, "2026-06-26", "S", 40.0, 30.0, 1, 2, 3, "rewetting", "D1", region_key=dal.HOUSTON_REGION_KEY)
    db.commit()
    return db


def _created(db, case):
    return dal.complaints_by_case_numbers(db, [case])[0]["created_at"].isoformat()


def test_facts_count_only_earlier_complaints_in_the_last_30_days(corpus):
    facts = triage_facts(corpus, 1, "Water Leak", as_of=_created(corpus, "A2"), exclude_case="A2")
    assert facts["recent_complaints_30d"] == 1  # A1; not A0 (too old), A2 (itself) or A3 (later)
    assert facts["recent_complaint_types"] == ["Water Leak"]


def test_facts_use_the_trigger_state_of_the_case_day_not_a_later_one(corpus):
    facts = triage_facts(corpus, 1, "Water Leak", as_of=_created(corpus, "A2"), exclude_case="A2")
    assert facts["trigger_state"] == "drying"
    assert facts["usdm_class"] == "D1"


def test_a_complaint_with_no_history_has_a_zero_count(corpus):
    facts = triage_facts(corpus, 2, "Water Service", as_of=_created(corpus, "B1"), exclude_case="B1")
    assert facts["recent_complaints_30d"] == 0 and facts["recent_complaint_types"] == []


@pytest.mark.parametrize("facts, decision", [
    ({"case_type": "Major Water Leak", "recent_complaints_30d": 0}, "fast_path"),
    ({"case_type": "Water Main Valve", "recent_complaints_30d": 3}, "fast_path"),
    ({"case_type": "Water Leak", "recent_complaints_30d": 1}, "promote"),
    ({"case_type": "Drainage", "recent_complaints_30d": 15}, "promote"),
    ({"case_type": "Water Leak", "recent_complaints_30d": 0}, None),
])
def test_rule(facts, decision):
    out = rule_triage(facts)
    assert (out.decision if out else None) == decision
    if out:
        assert out.reason.startswith("rule:")


def _fake_runner(calls, triage_decision="discard"):
    """Stands in for the model: records which agents ran and what Triage read."""
    outputs = {
        "Triage": TriageOutput(decision=triage_decision, reason="model"),
        "Investigator": InvestigatorOutput(claims=[], argument="a", signals_referenced=[]),
        "Skeptic": SkepticOutput(claims=[], argument="a", soil_claim_vetoed=False),
        "Adjudicator": Verdict(
            disposition="inspect", priority="high",
            decisive_evidence=[CitedClaim(field="complaint_history", value="2", interpretation="i")],
            rejected_counter_argument="r", explanation="e",
        ),
    }

    async def run(agent, prompt, context=None):
        calls.append((agent.name, prompt))
        return SimpleNamespace(final_output=outputs[agent.name])
    return run


@pytest.fixture()
def no_model(monkeypatch):
    monkeypatch.setattr(cascade, "load_calibration_notes", lambda con: [])
    monkeypatch.setattr(cascade, "model_for", lambda role: "test-model")


def test_a_recent_complaint_promotes_without_asking_the_model(no_model, monkeypatch):
    calls = []
    monkeypatch.setattr(cascade.Runner, "run", _fake_runner(calls))
    facts = {"case_type": "Water Leak", "recent_complaints_30d": 2}
    triage_out, verdict, _, _ = asyncio.run(cascade.run_cascade(None, None, "{}", "{}", triage_facts=facts))
    assert triage_out.decision == "promote"
    assert [name for name, _ in calls] == ["Investigator", "Skeptic", "Adjudicator"]
    assert verdict.disposition == "inspect"


def test_the_model_decides_the_rest_and_sees_the_facts(no_model, monkeypatch):
    calls = []
    monkeypatch.setattr(cascade.Runner, "run", _fake_runner(calls, triage_decision="discard"))
    facts = {"case_type": "Water Leak", "recent_complaints_30d": 0, "trigger_state": "rewetting"}
    triage_out, verdict, _, _ = asyncio.run(cascade.run_cascade(None, None, "{}", "{}", triage_facts=facts))
    assert triage_out.decision == "discard" and verdict is None
    assert [name for name, _ in calls] == ["Triage"]
    assert '"recent_complaints_30d": 0' in calls[0][1] and '"trigger_state": "rewetting"' in calls[0][1]


def test_without_facts_triage_gets_the_old_input(no_model, monkeypatch):
    calls = []
    monkeypatch.setattr(cascade.Runner, "run", _fake_runner(calls))
    asyncio.run(cascade.run_cascade(None, None, "{}", "{}"))
    assert calls[0][0] == "Triage" and "Triage facts" not in calls[0][1]


def _fake_cascade(seen):
    async def fake(con, ctx, complaint_summary, dossier_summary, ablation=None, triage_facts=None):
        seen[json.loads(complaint_summary)["case_number"]] = triage_facts
        return TriageOutput(decision="discard", reason="model"), None, None, None
    return fake


def test_backtest_records_the_facts_and_the_ablation_withholds_them(corpus, monkeypatch, tmp_path):
    cases = bt.pinned_cases(corpus, ["A2", "B1"], 30, ["Major Water Leak"])
    account = MireyeAccount(label="test", api_key="test-key-not-real")

    seen = {}
    monkeypatch.setattr(bt, "run_cascade", _fake_cascade(seen))
    result = asyncio.run(bt.run_backtest(corpus, account, cases, log=lambda _: None))
    assert seen["A2"]["recent_complaints_30d"] == 1
    rows = {r["case_number"]: r for r in result["results"]}
    assert rows["A2"]["recent_complaints_30d"] == 1 and rows["A2"]["triage_source"] == "rule"
    assert rows["B1"]["triage_source"] == "model"

    seen.clear()
    result = asyncio.run(bt.run_backtest(corpus, account, cases, ablation="no_triage_facts", log=lambda _: None))
    assert seen == {"A2": None, "B1": None}
    assert {r["triage_source"] for r in result["results"]} == {"model"}


def test_held_out_sample_never_uses_an_excluded_segment(corpus):
    cases = bt.sample_cases(corpus, "2026-07-15", n=10, seed=7, lookback_days=30, label_window_days=30,
                            escalation_case_types=["Major Water Leak"], exclude_segments={1})
    assert [c.segment_id for c in cases] == [2]


def test_trigger_state_without_a_region_is_houston_not_whichever_row_sorts_first(db):
    """Two regions share dates; with no region given the lookup must use Houston."""
    dal.upsert_moisture_day(db, "2026-06-25", "AAA", 0.0, 35.0, 1, 2, 3, "other", "D0", region_key="AAA")
    dal.upsert_moisture_day(
        db, "2026-06-25", dal.HOUSTON_REGION_KEY, 0.0, 35.0, 1, 2, 3, "drying", "D1",
        region_key=dal.HOUSTON_REGION_KEY,
    )
    assert dal.current_trigger_state(db)["trigger_state"] == "drying"
    assert dal.current_trigger_state(db, region_key="AAA")["trigger_state"] == "other"
