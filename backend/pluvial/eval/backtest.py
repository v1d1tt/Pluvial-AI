"""Backtest harness (design spec §8). Freezes at date T, feeds only
complaints <= T through the cascade, checks the escalation/recurrence label
at T+30d.

TEMPORAL ISOLATION is the part most backtests get wrong here, because
Pluvial-AI's memory persists by design: a naive backtest would let the
Investigator call dossier_lookup and see verdicts or calibration notes that
were only written AFTER T, leaking the future into the prediction. Every
tool in agents/tools.py that reads history must be filtered to `frozen_at`.
This module additionally re-derives a frozen guidance snapshot (only
calibration versions recorded before T) rather than reusing live guidance.
"""
from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import psycopg

from pluvial.agents.cascade import run_cascade
from pluvial.agents.context import CascadeContext
from pluvial.agents.triage import rule_triage, triage_facts
from pluvial.ingest.houston_311 import HOUSTON_TZ, houston_midnight
from pluvial.memory import dal
from pluvial.mireye.client import MireyeAccount
from pluvial.mireye.wrapper import MireyeToolWrapper, RunBudget


@dataclass
class BacktestCase:
    segment_id: int
    case_numbers: list[str]
    complaint_summary: str
    label: str  # confirmed_failure | no_failure, computed from data AFTER T, never shown to the agent
    created_at: datetime | None = None
    case_type: str | None = None
    label_reason: str | None = None  # escalation | repeat | none


def frozen_guidance_version(con: psycopg.Connection, frozen_at: str) -> int:
    return dal.frozen_guidance_version(con, frozen_at)


def build_backtest_cases(
    con: psycopg.Connection, frozen_at: str, label_window_days: int, escalation_case_types: list[str],
    max_cases: int | None = None,
    only_cases: list[str] | None = None,
) -> list[BacktestCase]:
    """Select complaints created on/before T, and compute their label from
    data strictly AFTER their own created_at + window — never from data
    the agent could see at decision time.

    only_cases pins the exact complaint set instead of taking the first N.
    Re-scoring a prior run's cases is the only way to compare two runs
    like for like, since any change to the corpus or the ordering shifts
    which complaints "the first N" refers to.

    max_cases is applied BEFORE labelling, not after. Labelling costs two
    queries per complaint, and against a remote Postgres those are network
    round trips: labelling the whole pre-T corpus (~390k complaints) issues
    ~780k sequential round trips and takes hours before the first agent
    runs. Truncating first is exactly equivalent — labelling neither
    reorders nor filters the candidates — but turns that into 2*max_cases
    queries."""
    rows = dal.complaints_up_to(con, frozen_at)
    rows = [r for r in rows if r["segment_id"] is not None]
    if only_cases:
        wanted = set(only_cases)
        rows = [r for r in rows if r["case_number"] in wanted]
        missing = wanted - {r["case_number"] for r in rows}
        if missing:
            raise ValueError(
                f"{len(missing)} pinned case(s) not found on/before {frozen_at}: "
                f"{sorted(missing)[:5]}"
            )
    elif max_cases:
        rows = rows[:max_cases]

    return [label_case(con, r, label_window_days, escalation_case_types) for r in rows]


def label_case(
    con: psycopg.Connection, r: dict, label_window_days: int, escalation_case_types: list[str],
) -> BacktestCase:
    """The label looks only at the window strictly after the complaint:
    an escalating case type, or any other complaint on the same segment."""
    window_end = r["created_at"] + timedelta(days=label_window_days)
    escalated = dal.escalating_complaint(
        con, r["segment_id"], r["created_at"], window_end, escalation_case_types
    )
    repeat = dal.repeat_complaint(
        con, r["segment_id"], r["created_at"], window_end, exclude_case=r["case_number"]
    )
    reason = "escalation" if escalated else ("repeat" if repeat else "none")
    return BacktestCase(
        segment_id=r["segment_id"],
        case_numbers=[r["case_number"]],
        complaint_summary=json.dumps(r, default=str),
        label="confirmed_failure" if reason != "none" else "no_failure",
        created_at=r["created_at"],
        case_type=r.get("incident_case_type"),
        label_reason=reason,
    )


def sample_cases(
    con: psycopg.Connection,
    frozen_at: str,
    n: int,
    seed: int,
    lookback_days: int,
    label_window_days: int,
    escalation_case_types: list[str],
    exclude_segments: set[int] | frozenset[int] = frozenset(),
) -> list[BacktestCase]:
    """A seeded random sample of n complaints from the lookback_days up to
    frozen_at (a date means 00:00 Houston time), at most one per street
    segment, never on a segment in exclude_segments (the held-out check
    leaves out every segment of the tuning set).

    One per segment keeps the Mireye cost at one lookup a case, and stops
    two cases on one street from sharing a label. The hackathon took the
    oldest complaints instead; with only 2026 data that would be New Year's
    week, with no history before it. The same seed always gives the same
    cases, so a run can be repeated or resumed."""
    end = houston_midnight(frozen_at) if len(frozen_at) == 10 else datetime.fromisoformat(frozen_at)
    if end.tzinfo is None:
        end = end.replace(tzinfo=HOUSTON_TZ)
    start = end - timedelta(days=lookback_days)
    rows = [
        r for r in dal.complaints_up_to(con, frozen_at)
        if r["segment_id"] is not None and r["created_at"] >= start
        and r["segment_id"] not in exclude_segments
    ]
    rows.sort(key=lambda r: r["case_number"])
    random.Random(seed).shuffle(rows)
    picked, seen = [], set()
    for r in rows:
        if r["segment_id"] in seen:
            continue
        seen.add(r["segment_id"])
        picked.append(r)
        if len(picked) == n:
            break
    return [label_case(con, r, label_window_days, escalation_case_types) for r in picked]


def pinned_cases(
    con: psycopg.Connection, case_numbers: list[str], label_window_days: int, escalation_case_types: list[str],
) -> list[BacktestCase]:
    """The cases named in a committed case list, in its order, labelled
    from the data as it is now. A list keeps the case set fixed when the
    data is re-imported: the sample's shuffle depends on how many complaints
    fall in the window, so moving the window by a few hours (as the time
    zone fix did) redraws almost every case, and each new case costs a
    Mireye lookup."""
    rows = {r["case_number"]: r for r in dal.complaints_by_case_numbers(con, case_numbers)}
    missing = [c for c in case_numbers if c not in rows]
    if missing:
        raise ValueError(f"{len(missing)} listed case(s) not in the database: {missing[:5]}")
    return [label_case(con, rows[c], label_window_days, escalation_case_types) for c in case_numbers]


def read_case_list(path: Path) -> list[str]:
    return [line.split()[0] for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")]


def is_soil_field(field: str) -> bool:
    """A claim that leans on SSURGO soil. soil_map_unit_name is the gate
    itself ('Urban land'), cited to explain why soil is silent, so it does
    not count as a soil claim."""
    f = field.lower()
    return f.startswith("soil") and f not in ("soil_map_unit_name", "soil_usable")


def _cites_soil(claims) -> bool:
    return any(is_soil_field(c.field) for c in claims or [])


class DailyLimitReached(RuntimeError):
    """The model provider refused for the rest of the day. The finished cases
    are saved; running the same command again resumes after them."""


# Provider-side failures say nothing about the model's reasoning: a rerun
# tries those cases again. A model failure (bad output, too many turns) is a
# result and is kept.
TRANSIENT_ERRORS = ("InternalServerError", "APIConnectionError", "APITimeoutError")


def _read_checkpoint(path: Path | None) -> dict[str, dict]:
    if path is None or not path.exists():
        return {}
    done = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            if (row.get("error") or "").startswith(TRANSIENT_ERRORS):
                done.pop(row["case_number"], None)
                continue
            done[row["case_number"]] = row
    return done


async def run_backtest(
    con: psycopg.Connection,
    account: MireyeAccount,
    cases: list[BacktestCase],
    run_budget_ceiling: int = 0,
    ablation: str | None = None,
    checkpoint: Path | None = None,
    log=print,
) -> dict:
    """Run the cascade on each case and score it.

    Each case is judged as of its own complaint time: the tools see nothing
    after it (no later complaints, no later verdicts or calibration). The
    hackathon froze every case at one date T, so a case from early in the
    window could see complaints from its own label window.

    ablation=None runs the real cascade; 'no_moisture' or 'no_memory' runs
    the design spec §8 ablation on the same cases; 'no_triage_facts' gives
    Triage only the segment row, as before issue #22, so the old Triage can
    be scored on new cases.

    checkpoint: one JSON line per finished case. A rerun skips those cases,
    so a run cut off by the free tier's daily limit continues the next day."""
    import openai

    from pluvial.mireye.client import MireyeClient

    done = _read_checkpoint(checkpoint)
    results = []
    with MireyeClient(account) as client:
        for k, case in enumerate(cases, 1):
            case_number = case.case_numbers[0]
            if case_number in done:
                results.append(done[case_number])
                continue
            as_of = case.created_at.isoformat() if case.created_at else None
            ctx = CascadeContext(
                con=con,
                mireye=MireyeToolWrapper(con, client, RunBudget(ceiling=run_budget_ceiling)),
                run_budget=RunBudget(ceiling=run_budget_ceiling),
                guidance_version=frozen_guidance_version(con, as_of) if as_of else 0,
                frozen_at=as_of,
            )
            seg = dal.get_segment(con, case.segment_id) or {}
            dossier_summary = json.dumps({"segment": seg, "as_of": as_of}, default=str)
            facts = triage_facts(con, case.segment_id, case.case_type, as_of=as_of, exclude_case=case_number)
            use_facts = ablation != "no_triage_facts"
            row = {
                "case_number": case_number,
                "segment_id": case.segment_id,
                "created_at": as_of,
                "case_type": case.case_type,
                "label": case.label,
                "label_reason": case.label_reason,
                "soil_usable": seg.get("soil_usable"),
                "recent_complaints_30d": facts["recent_complaints_30d"],
            }
            try:
                triage_out, verdict, inv, skep = await run_cascade(
                    con, ctx, case.complaint_summary, dossier_summary, ablation=ablation,
                    triage_facts=facts if use_facts else None,
                )
            except openai.RateLimitError as e:
                raise DailyLimitReached(
                    f"model refused after {len(results)} of {len(cases)} cases: {e}"
                ) from e
            except Exception as e:  # a failed case is reported, not hidden
                row.update(error=f"{type(e).__name__}: {e}"[:300], flagged=None, disposition="error")
            else:
                row.update(
                    error=None,
                    triage=triage_out.decision,
                    triage_source="rule" if use_facts and rule_triage(facts) else "model",
                    triage_reason=triage_out.reason,
                    disposition=verdict.disposition if verdict else "discarded_at_triage",
                    priority=verdict.priority if verdict else None,
                    flagged=verdict is not None and verdict.disposition in ("dispatch", "inspect"),
                    investigator_soil_claim=_cites_soil(inv.claims) if inv else False,
                    soil_claim_vetoed=bool(skep and skep.soil_claim_vetoed),
                    verdict_soil_cited=_cites_soil(verdict.decisive_evidence) if verdict else False,
                    verdict={
                        "verdict": verdict.model_dump(),
                        "investigator": inv.model_dump() if inv else None,
                        "skeptic": skep.model_dump() if skep else None,
                    } if verdict else None,
                )
            results.append(row)
            if checkpoint is not None:
                checkpoint.parent.mkdir(parents=True, exist_ok=True)
                with checkpoint.open("a") as f:
                    f.write(json.dumps(row, default=str) + "\n")
            log(f"  case {k}/{len(cases)} {case_number}: {row['disposition']} (label {case.label})")

    return score_results(results)


def publish_verdicts(con: psycopg.Connection, results: list[dict], agent_version: str) -> int:
    """Write the backtest verdicts to the verdicts table, so the board pages
    show them. Done after the run, never during it, and stamped with each
    case's own time in frozen_at. Cases already published are skipped."""
    n = 0
    for r in results:
        if not r.get("verdict") or dal.verdict_exists_for_case(con, r["case_number"]):
            continue
        v = r["verdict"]["verdict"]
        dal.record_verdict(con, dal.VerdictRecord(
            segment_id=r["segment_id"],
            case_numbers=[r["case_number"]],
            disposition=v["disposition"],
            priority=v["priority"],
            reasoning={
                "investigator": r["verdict"]["investigator"],
                "skeptic": r["verdict"]["skeptic"],
                "adjudicator_explanation": v["explanation"],
            },
            cited_evidence=v["decisive_evidence"],
            rejected_counter_argument=v["rejected_counter_argument"],
            invalidation_condition=v.get("invalidation_condition"),
            agent_version=agent_version,
            frozen_at=r["created_at"],
        ))
        n += 1
    con.commit()
    return n


CSV_COLUMNS = [
    "case_number", "segment_id", "created_at", "case_type", "label", "label_reason",
    "soil_usable", "recent_complaints_30d", "triage", "triage_source", "disposition", "priority", "flagged",
    "investigator_soil_claim", "soil_claim_vetoed", "verdict_soil_cited", "error",
]


def write_outputs(result: dict, config: dict, out_dir: Path, stem: str) -> tuple[Path, Path]:
    """<stem>.json (summary, config, every case with its full reasoning),
    <stem>.csv (one flat row per case) and <stem>_config.csv (key, value):
    the two CSVs are what the R report reads, with base R only."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, csv_path = out_dir / f"{stem}.json", out_dir / f"{stem}.csv"
    summary = {k: v for k, v in result.items() if k != "results"}
    json_path.write_text(json.dumps(
        {"summary": summary, "config": config, "results": result["results"]}, indent=2, default=str,
    ) + "\n")
    with (out_dir / f"{stem}_config.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "value"])
        for k, v in config.items():
            w.writerow([k, ", ".join(v) if isinstance(v, list) else ("" if v is None else v)])
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in result["results"]:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in CSV_COLUMNS})
    return json_path, csv_path


def score_results(results: list[dict]) -> dict:
    """Cases that errored are counted apart and left out of the scores."""
    errors = [r for r in results if r.get("error")]
    all_results, results = results, [r for r in results if not r.get("error")]
    tp = sum(1 for r in results if r["flagged"] and r["label"] == "confirmed_failure")
    fp = sum(1 for r in results if r["flagged"] and r["label"] == "no_failure")
    fn = sum(1 for r in results if not r["flagged"] and r["label"] == "confirmed_failure")
    tn = sum(1 for r in results if not r["flagged"] and r["label"] == "no_failure")

    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None

    return {
        "n": len(results),
        "n_errors": len(errors),
        "true_positive": tp, "false_positive": fp, "false_negative": fn, "true_negative": tn,
        "precision": precision, "recall": recall,
        "results": all_results,  # kept for per-case failure inspection (design brief rule 6)
    }
