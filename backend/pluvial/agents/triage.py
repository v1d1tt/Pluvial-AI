"""What Triage sees, and the part of its rule that code decides.

The Triage prompt says it gets the segment's soil class, the trigger state
and the recent complaint count, and that a recent complaint on the same
segment is itself a reason to promote. Until issue #22 it got only the
segment row: no complaint history and no trigger state. With nothing but
"Low" or unusable soil in front of it, the model called most complaints
routine and discarded them, including 9 of the 13 missed escalations that
already had an earlier complaint on their segment.

triage_facts() builds the facts the prompt promises, bounded by the case's
own time. rule_triage() applies the two parts of the prompt's rule that
need no judgement: an emergency case type is fast-pathed, and a segment
with a complaint in the last 30 days is promoted. The model decides the
rest (soil and trigger state) with the same facts in front of it. A rule
in code cannot be skipped by the model; an instruction can.
"""
from __future__ import annotations

from pluvial.agents.models import TriageOutput
from pluvial.ingest.houston_311 import houston_date
from pluvial.memory import dal

# The window of the neighbourhood_complaints tool the Investigator uses.
# Not tuned on the backtest cases.
RECENT_DAYS = 30

# The case types the Triage prompt calls emergencies. The same two types
# make a backtest label an escalation.
FAST_PATH_CASE_TYPES = ("Major Water Leak", "Water Main Valve")


def _value(field):
    return field.get("value") if isinstance(field, dict) else field


def triage_facts(
    con, segment_id: int, case_type: str | None, as_of: str | None = None, exclude_case: str | None = None,
) -> dict:
    """Facts known at `as_of` (default: now). Nothing after it is read."""
    seg = dal.get_segment(con, segment_id) or {}
    profile = seg.get("profile") or {}
    recent = dal.neighbourhood_complaints(con, segment_id, days=RECENT_DAYS, as_of=as_of, exclude_case=exclude_case)
    state = dal.current_trigger_state(con, as_of=houston_date(as_of)) or {}
    return {
        "case_type": case_type,
        "recent_complaints_30d": len(recent),
        "recent_complaint_types": sorted({r.get("incident_case_type") or "unknown" for r in recent}),
        "trigger_state": state.get("trigger_state"),
        "usdm_class": state.get("usdm_class"),
        "soil_usable": seg.get("soil_usable"),
        "soil_map_unit_name": _value(profile.get("soil_map_unit_name")),
        "soil_shrink_swell_class": _value(profile.get("soil_shrink_swell_class")),
    }


def rule_triage(facts: dict) -> TriageOutput | None:
    """The decision when the rule settles it, else None (the model decides)."""
    if facts.get("case_type") in FAST_PATH_CASE_TYPES:
        return TriageOutput(decision="fast_path", reason=f"rule: case type {facts['case_type']} is an emergency")
    n = facts.get("recent_complaints_30d") or 0
    if n >= 1:
        return TriageOutput(
            decision="promote",
            reason=f"rule: {n} other complaint(s) on this segment in the last {RECENT_DAYS} days",
        )
    return None
