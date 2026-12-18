import asyncio
import csv
import json
import os
from pathlib import Path

import duckdb
import typer
from dotenv import load_dotenv

from pluvial.agents import calibrator
from pluvial.agents.live import process_new_complaints
from pluvial.agents.reawaken import scan_and_reawaken
from pluvial.ingest import houston_311, moisture_sync, osm_pbf, osm_segments
from pluvial.memory import dal
from pluvial.mireye.client import MireyeAccount
from pluvial.mireye.wrapper import MireyeToolWrapper, RunBudget
from pluvial.mireye.profile_job import run_profiling_shard, select_stratified_segments, shard_by_longitude

load_dotenv()

app = typer.Typer(help="Pluvial-AI: Mireye x Houston 311 water-main-failure agent")


@app.callback()
def _setup() -> None:
    """Point the Agents SDK at LLM_BASE_URL. Commands that need no model
    still work without a key."""
    from pluvial import llm

    try:
        llm.configure()
    except llm.LLMNotConfigured:
        pass


@app.command()
def check_model() -> None:
    """One tool call and one typed answer per configured model. Used by
    ./demo.sh --check. Prints one line per model, never the key."""
    from pluvial import llm

    failed = False
    for model, role in {llm.model_for(r): r for r in ("triage", "reasoning", "orchestrator")}.items():
        result = asyncio.run(llm.model_check(role))
        mark = "OK  " if result["ok"] else "FAIL"
        typer.echo(f"{mark} model {model} ({llm.base_url()}): {result['detail']}")
        failed = failed or not result["ok"]
    raise typer.Exit(1 if failed else 0)


@app.command()
def lookups() -> None:
    """This month's Mireye lookups: used, limit, left."""
    from pluvial.mireye.lookups import LookupLedger

    s = LookupLedger().summary()
    typer.echo(f"Mireye lookups this month: {s['used']} used, {s['left']} left of {s['limit']}")

DEFAULT_DUCKDB = Path("../data/pluvial.duckdb")
DEFAULT_DATA_DIR = Path("../data")
DEFAULT_RAW = Path("../data/raw/houston_311")
DEFAULT_OSM_CACHE = Path("../data/raw/osm_streets_houston.json")
DEFAULT_OSM_PBF = Path("../data/raw/osm/texas-latest.osm.pbf")

ESCALATION_CASE_TYPES = ["Major Water Leak", "Water Main Valve"]


@app.command()
def ingest_311(db: Path = DEFAULT_DUCKDB, raw_dir: Path = DEFAULT_RAW) -> None:
    """Parse Houston 311 extracts into DuckDB and build the clean complaints table."""
    houston_311.ingest_all(db, raw_dir)


@app.command()
def snap_streets(db: Path = DEFAULT_DUCKDB, pbf: Path = DEFAULT_OSM_PBF) -> None:
    """Extract Houston-area street geometry from a local OSM PBF extract and
    snap complaints to the nearest segment.

    Uses a local Geofabrik Texas extract rather than the live Overpass API —
    that shared instance proved unreliable in practice (cycled between
    working and refusing connections mid-run). Download it once:
      curl -sL -o data/raw/osm/texas-latest.osm.pbf \\
        https://download.geofabrik.de/north-america/us/texas-latest.osm.pbf
    """
    osm_pbf.run(db, pbf)


@app.command()
def snap_streets_overpass(db: Path = DEFAULT_DUCKDB, cache: Path = DEFAULT_OSM_CACHE) -> None:
    """Legacy path: fetch street geometry from the live Overpass API instead
    of a local PBF extract. Kept for environments where downloading the
    715MB Texas PBF isn't practical, but expect it to be flaky — see
    snap-streets' docstring for what happened when this was the default."""
    osm_segments.run(db, cache)


@app.command()
def sync_complaints(duckdb_path: Path = DEFAULT_DUCKDB, batch_size: int = 5000) -> None:
    """Copy ingested 311 complaints (and their referenced street segments,
    as unprofiled stubs) from the DuckDB warehouse into the Postgres memory
    store, so agents/backtest/reawaken can query them. Never touches a
    segment's Mireye profile if one is already cached."""
    from pluvial.ingest.rebuild import sync_duckdb_to_postgres

    dal.init_db()
    duck = duckdb.connect(str(duckdb_path))
    duck.execute("INSTALL spatial"); duck.execute("LOAD spatial")
    sync_duckdb_to_postgres(duck, batch_size=batch_size, log=typer.echo)


@app.command()
def rebuild_data(
    data_dir: Path = DEFAULT_DATA_DIR,
    years: str = typer.Option("2026", help="Comma-separated 311 extract years, e.g. 2024,2026"),
) -> None:
    """Rebuild the free Houston data from scratch: download the 311 extracts
    (about 300 MB a year) and the Texas OSM file (about 730 MB), parse, snap,
    copy into Postgres, sync NOAA rain and USDM drought, print row counts.
    Spends no Mireye lookups and no model calls."""
    from pluvial.ingest.rebuild import rebuild

    rebuild(data_dir, tuple(int(y) for y in years.split(",")), log=typer.echo)


@app.command()
def sync_moisture(lookback_days: int = 120) -> None:
    """Pull NOAA NCEI daily precipitation and the weekly USDM class (Harris
    County) into memory."""
    from pluvial.ingest.usdm import HARRIS_COUNTY_FIPS

    n = moisture_sync.sync(lookback_days, usdm_fips=HARRIS_COUNTY_FIPS)
    typer.echo(f"synced {n} days of moisture history")


@app.command()
def profile_study_area(
    duckdb_path: Path = DEFAULT_DUCKDB,
    n_target: int = 2000,
    monthly_ceiling_per_account: int = 25000,
    batch_size: int = 25,
    idempotency_salt: str = "",
) -> None:
    """Phase 2: select a stratified sample of segments and bulk-fetch their
    Mireye profile, sharded across up to 3 accounts by geography."""
    duck = duckdb.connect(str(duckdb_path))
    duck.execute("INSTALL spatial"); duck.execute("LOAD spatial")

    segments = select_stratified_segments(duck, n_target=n_target)
    typer.echo(f"selected {len(segments)} segments with complaint history")

    keys = [os.environ.get(f"MIREYE_API_KEY_{i}") for i in (1, 2, 3)]
    accounts = [MireyeAccount(label=f"shard-{i+1}", api_key=k) for i, k in enumerate(keys) if k]
    if not accounts:
        typer.echo("no MIREYE_API_KEY_1/2/3 set in .env — aborting before spending anything", err=True)
        raise typer.Exit(1)

    shards = shard_by_longitude(segments, len(accounts))
    for account, shard in zip(accounts, shards):
        typer.echo(f"[{account.label}] {len(shard)} segments")
        run_profiling_shard(
            account, shard, monthly_ceiling_per_account,
            idempotency_salt=idempotency_salt, batch_size=batch_size,
        )


@app.command()
def process_queue(
    account_label: str = "shard-1",
    run_budget_ceiling: int = 0,
    since: str = None,
    until: str = None,
    max_cases: int = 100,
) -> None:
    """Phase 4's production entrypoint: run the cascade over complaints that
    don't have a verdict yet and write one for each. This is what populates
    GET /queue and gives the Calibrator/reawaken loop something to work
    with — nothing else calls dal.record_verdict except reawaken, which
    needs a verdict to already exist. run_budget_ceiling=0 keeps this
    cache-only (no live Mireye spend) unless you explicitly raise it."""
    key = os.environ.get("MIREYE_API_KEY_1")
    if not key:
        typer.echo("MIREYE_API_KEY_1 not set", err=True)
        raise typer.Exit(1)
    account = MireyeAccount(label=account_label, api_key=key)
    with dal.connect() as con:
        guidance_version = dal.latest_guidance_version(con)
        new_ids = asyncio.run(
            process_new_complaints(
                con, account, run_budget_ceiling, guidance_version,
                since=since, until=until, max_cases=max_cases,
            )
        )
    typer.echo(f"recorded {len(new_ids)} verdicts: {new_ids}")


@app.command()
def calibrate() -> None:
    """Phase 6: run the weekly Calibrator — outcome harvest, metrics, guidance diff."""
    with dal.connect() as con:
        version = calibrator.run_calibration(con, ESCALATION_CASE_TYPES)
    typer.echo(f"calibration version {version} recorded")


@app.command()
def reawaken(
    account_label: str = "shard-1",
    run_budget_ceiling: int = 200,
    mode: str = typer.Option(
        "triage",
        help="'triage' re-opens 311 verdicts; 'address' re-opens threat rulings whose "
             "moisture condition now holds — the 'watch this address' loop.",
    ),
) -> None:
    """Scan rulings that stated a physical precondition for reconsideration
    and re-argue the ones whose precondition now holds — unprompted."""
    key = os.environ.get("MIREYE_API_KEY_1")
    if not key:
        typer.echo("MIREYE_API_KEY_1 not set", err=True)
        raise typer.Exit(1)
    if mode not in ("triage", "address"):
        raise typer.BadParameter("mode must be 'triage' or 'address'")
    account = MireyeAccount(label=account_label, api_key=key)
    with dal.connect() as con:
        version = dal.latest_guidance_version(con)
        if mode == "address":
            from pluvial.agents.reawaken import scan_and_reawaken_addresses

            new_ids = asyncio.run(scan_and_reawaken_addresses(con, account, version))
            typer.echo(f"reawakened {len(new_ids)} threat rulings: {new_ids}")
            return
        new_ids = asyncio.run(scan_and_reawaken(con, account, run_budget_ceiling, version))
    typer.echo(f"reawakened {len(new_ids)} verdicts: {new_ids}")


BACKTEST_FROZEN_AT = "2026-07-15"  # the hackathon's freeze date
REPORT_DATA_DIR = Path("../docs/report/data")


BACKTEST_CASE_LIST = REPORT_DATA_DIR / "backtest_cases_2026-07-15.txt"  # the tuning set


def _case_list_path(frozen_at: str) -> Path:
    return REPORT_DATA_DIR / f"backtest_cases_{frozen_at}.txt"


def _backtest_cases(con, frozen_at: str, n_cases: int, seed: int, lookback_days: int, label_window_days: int):
    """The committed case list for frozen_at when it exists (a published
    run's exact cases), else a fresh seeded sample. A fresh sample for any
    other date leaves out every segment of the tuning set, so a held-out
    check never reuses a street that the Triage rule was looked at on."""
    from pluvial.eval.backtest import pinned_cases, read_case_list, sample_cases

    path = _case_list_path(frozen_at)
    if path.exists():
        return pinned_cases(con, read_case_list(path), label_window_days, ESCALATION_CASE_TYPES)
    tuning = {int(line.split()[1]) for line in BACKTEST_CASE_LIST.read_text().splitlines()
              if line.strip() and not line.startswith("#")} if BACKTEST_CASE_LIST.exists() else set()
    return sample_cases(
        con, frozen_at, n_cases, seed, lookback_days, label_window_days, ESCALATION_CASE_TYPES,
        exclude_segments=tuning,
    )


def _write_case_list(frozen_at: str, cases, seed: int, lookback_days: int) -> Path:
    path = _case_list_path(frozen_at)
    header = (
        f"# The {len(cases)} backtest cases (case number, street segment id), in run order.\n"
        f"# Drawn by sample_cases(seed={seed}) from the {lookback_days} days before {frozen_at} (Houston time),\n"
        f"# leaving out every segment of the tuning set ({BACKTEST_CASE_LIST.name}).\n"
    )
    path.write_text(header + "".join(f"{c.case_numbers[0]} {c.segment_id}\n" for c in cases))
    return path


def _mireye_account(label: str = "shard-1") -> MireyeAccount:
    key = os.environ.get("MIREYE_API_KEY_1")
    if not key:
        typer.echo("MIREYE_API_KEY_1 not set", err=True)
        raise typer.Exit(1)
    return MireyeAccount(label=label, api_key=key)


@app.command()
def profile_backtest_cases(
    frozen_at: str = BACKTEST_FROZEN_AT,
    n_cases: int = 50,
    seed: int = 7,
    lookback_days: int = 30,
    label_window_days: int = 30,
    confirm: bool = typer.Option(False, help="Actually use the lookups. Without it this prints the count and a free quote."),
) -> None:
    """Fetch the Mireye profile of each backtest case's street segment (one
    lookup per segment not cached yet). The backtest itself then runs
    cache-only."""
    from pluvial.mireye.client import MireyeClient
    from pluvial.mireye.fields import ALL_FIELDS
    from pluvial.mireye.lookups import LookupLedger

    with dal.connect() as con:
        cases = _backtest_cases(con, frozen_at, n_cases, seed, lookback_days, label_window_days)
        segs = []
        for c in cases:
            seg = dal.get_segment(con, c.segment_id)
            if not (seg and seg.get("profile")):
                segs.append((c.segment_id, seg["centroid_lat"], seg["centroid_lon"], seg.get("name"), seg.get("highway_class")))
    summary = LookupLedger().summary()
    typer.echo(f"{len(cases)} cases, {len(segs)} segments need a lookup; "
               f"{summary['used']} used this month, {summary['left']} left")
    if (confirm or not segs) and not _case_list_path(frozen_at).exists():
        typer.echo(f"pinned the cases in {_write_case_list(frozen_at, cases, seed, lookback_days)}")
    if not segs:
        return
    account = _mireye_account()
    if not confirm:
        with MireyeClient(account) as client:
            quote = client.quote(ALL_FIELDS, locations=min(len(segs), 25))  # the quote takes at most 25
        typer.echo(f"free quote: {quote.get('price_per_location_usd')} USD per location, {len(segs)} locations "
                   "(the quote does not count free lookups). Re-run with --confirm to fetch.")
        return
    run_profiling_shard(account, segs, monthly_ceiling=len(segs), batch_size=25)


@app.command()
def backtest(
    frozen_at: str = typer.Option(BACKTEST_FROZEN_AT, help="Cases come from the lookback days up to this date"),
    n_cases: int = 50,
    seed: int = 7,
    lookback_days: int = 30,
    label_window_days: int = 30,
    run_budget_ceiling: int = typer.Option(0, help="0 = cache only: no Mireye lookup during the run"),
    ablation: str = typer.Option(
        None, help="None, 'no_moisture', 'no_memory' (design spec §8), or 'no_triage_facts' (Triage as before issue #22)",
    ),
    run_name: str = typer.Option("full", help="Names the output files when there is no ablation"),
    out_dir: Path = REPORT_DATA_DIR,
    publish: bool = typer.Option(True, help="Write the verdicts to the board after the run"),
) -> None:
    """Backtest the 311 cascade on a seeded sample of complaints, each judged
    as of its own time, scored against the escalation/repeat label in the
    30 days after it. Resumable: finished cases are kept in a checkpoint
    file, so a run stopped by the model's daily limit continues where it
    stopped."""
    from pluvial import llm
    from pluvial.eval.backtest import DailyLimitReached, publish_verdicts, run_backtest, write_outputs

    account = _mireye_account()
    tag = ablation or run_name
    stem = f"backtest_{tag}_{frozen_at}"
    checkpoint = DEFAULT_DATA_DIR / f"{stem}.checkpoint.jsonl"
    with dal.connect() as con:
        cases = _backtest_cases(con, frozen_at, n_cases, seed, lookback_days, label_window_days)
        missing = [c.segment_id for c in cases if not (dal.get_segment(con, c.segment_id) or {}).get("profile")]
        if missing and run_budget_ceiling == 0:
            typer.echo(f"{len(missing)} case segments have no Mireye profile; run profile-backtest-cases first", err=True)
            raise typer.Exit(1)
        try:
            result = asyncio.run(run_backtest(
                con, account, cases, run_budget_ceiling, ablation=ablation,
                checkpoint=checkpoint, log=typer.echo,
            ))
        except DailyLimitReached as e:
            typer.echo(f"stopped: {e}\nFinished cases are saved in {checkpoint}; run the same command again later.", err=True)
            raise typer.Exit(2)
        config = {
            "frozen_at": frozen_at, "n_cases": n_cases, "seed": seed, "lookback_days": lookback_days,
            "label_window_days": label_window_days, "escalation_case_types": ESCALATION_CASE_TYPES,
            "ablation": ablation, "model_triage": llm.model_for("triage"),
            "model_reasoning": llm.model_for("reasoning"), "llm_base_url": os.environ.get("LLM_BASE_URL"),
            "data": "Houston 311 2026 YTD extract, OSM Geofabrik Texas, NOAA NCEI, USDM, Mireye",
        }
        json_path, csv_path = write_outputs(result, config, out_dir, stem)
        if publish and not ablation:
            n = publish_verdicts(con, result["results"], agent_version=f"backtest-{frozen_at}")
            typer.echo(f"published {n} verdicts to the board")
    summary = {k: v for k, v in result.items() if k != "results"}
    typer.echo(json.dumps(summary, indent=2))
    typer.echo(f"wrote {json_path} and {csv_path}")


@app.command()
def repair_backtest(
    frozen_at: str = typer.Option(
        None,
        help="Single ISO date to freeze at. If omitted, runs a rolling sweep across 6 dates (2023-01 to 2025-07).",
    ),
    observation_months: int = typer.Option(6, help="How many months after T to look for repairs"),
    run_budget_ceiling: int = 0,
    max_segments: int | None = typer.Option(None, help="Cap the number of segments per window"),
    account_label: str = "shard-1",
) -> None:
    """Backtest the cascade against repair-proxy labels: 'did the city
    actually close/fix something on this segment within N months of the
    complaint?' instead of the escalation/recurrence proxy.

    Without --frozen-at, runs a rolling sweep across 6 dates spaced
    6 months apart (Jan and Jul, 2023–2025). With --frozen-at, runs
    a single window.
    """
    from pluvial.eval.repair_backtest import (
        run_repair_backtest_sweep,
        run_repair_backtest_window,
    )

    key = os.environ.get("MIREYE_API_KEY_1")
    if not key:
        typer.echo("MIREYE_API_KEY_1 not set", err=True)
        raise typer.Exit(1)
    account = MireyeAccount(label=account_label, api_key=key)

    with dal.connect() as con:
        if frozen_at:
            result = asyncio.run(run_repair_backtest_window(
                con, account, frozen_at, observation_months,
                run_budget_ceiling, max_segments,
            ))
            out = {
                "mode": "repair_backtest",
                "frozen_at": result.frozen_at,
                "window_end": result.window_end,
                "n": result.n,
                "precision": result.precision,
                "recall": result.recall,
                "label_distribution": result.label_distribution,
                "true_positive": result.true_positive,
                "false_positive": result.false_positive,
                "false_negative": result.false_negative,
                "true_negative": result.true_negative,
                "results": result.results,
            }
        else:
            out = asyncio.run(run_repair_backtest_sweep(
                con, account,
                observation_months=observation_months,
                run_budget_ceiling=run_budget_ceiling,
                max_segments=max_segments,
            ))

    summary = {k: v for k, v in out.items() if k != "results" and k != "per_window"}
    if "per_window" in out:
        summary["per_window"] = [
            {k: v for k, v in w.items() if k != "results"}
            for w in out["per_window"]
        ]
    typer.echo(json.dumps(summary, indent=2, default=str))

    tag = frozen_at.replace(":", "-") if frozen_at else "sweep"
    out_path = DEFAULT_DATA_DIR / f"repair_backtest_{tag}.json"
    out_path.write_text(json.dumps(out, indent=2, default=str))
    typer.echo(f"full results written to {out_path}")


@app.command()
def negative_control(
    sample_size: int = 200,
    run_full: bool = False,
    profile_limit: int = 10,
    lookup_ceiling: int = 10,
    account_label: str = "shard-1",
) -> None:
    """Phase 5 (design spec §8). Default: sanity-check the premise without
    spending anything — what fraction of a live NYC 311 sample even has
    usable soil data (design research found 3/12; expect a similarly low
    rate, not Houston's 11/12). Pass --run-full to actually profile
    `profile_limit` of those points through Mireye (quoted against
    lookup_ceiling first) and run the unmodified cascade over them,
    reporting whether the soil_usable gate ever gets bypassed."""
    from pluvial.eval.negative_control import expected_soil_usable_rate, pull_nyc_sample

    sample = pull_nyc_sample(sample_size)
    typer.echo(f"pulled {len(sample)} NYC water/sewer complaints")

    if not run_full:
        typer.echo(
            "NOTE: sample only, nothing spent. Pass --run-full to profile a subset "
            "through Mireye and run the cascade — see design spec §8."
        )
        return

    from pluvial.eval.negative_control import profile_nyc_sample, run_negative_control

    account = _mireye_account(account_label)

    # The profiles are saved before any model call, so a failed cascade never
    # makes us pay for the same NYC points twice.
    profiles_path = DEFAULT_DATA_DIR / "nyc_profiles.json"
    if profiles_path.exists():
        profiled = json.loads(profiles_path.read_text())
        typer.echo(f"reusing {len(profiled)} saved NYC profiles from {profiles_path}")
    else:
        subset = sample[:profile_limit]
        profiled = profile_nyc_sample(account, subset, lookup_ceiling)
        profiles_path.write_text(json.dumps(profiled, indent=2, default=str))
        typer.echo(f"profiled {len(profiled)} NYC points through Mireye")

    usable_rate = expected_soil_usable_rate([p["profile"] for p in profiled])
    typer.echo(f"soil-usable rate: {usable_rate:.0%}")

    with dal.connect() as con:
        guidance_version = dal.latest_guidance_version(con)
        result = asyncio.run(run_negative_control(con, account, profiled, guidance_version))

    typer.echo(json.dumps({k: v for k, v in result.items() if k != "results"}, indent=2))
    REPORT_DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORT_DATA_DIR / "negative_control_nyc.json"
    out_path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    with (REPORT_DATA_DIR / "negative_control_nyc.csv").open("w", newline="") as f:
        cols = ["unique_key", "soil_usable", "disposition", "false_soil_claim",
                "soil_claim_vetoed", "verdict_soil_cited", "gate_failure", "error"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in result["results"]:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    typer.echo(f"full per-case results written to {out_path}")


@app.command()
def analyze_address(
    address: str,
    confirm: bool = typer.Option(False, help="Actually use the Mireye lookups. Without it this stops at the plan."),
    threats: str = "foundation,service_lines,subsidence",
    run_budget_ceiling: int = 500,
) -> None:
    """Address mode from the command line: geocode, plan nine sample points,
    quote, and — only with --confirm — fetch live and run the three
    adversarial cascades.

    The same two-step gate the UI uses. Without --confirm this prints the
    plan and the quote and spends nothing, which is also how you check that
    an address geocodes before paying to profile it.
    """
    from pluvial import analyze
    from pluvial.agents.address_cascade import record_rulings, run_all_threats
    from pluvial.agents.context import AddressContext
    from pluvial.mireye.accounts import MireyeClientPool

    dal.init_db()
    with dal.connect(autocommit=True) as con, MireyeClientPool() as client:
        # An address that does not geocode is an ordinary outcome of typing
        # one, not a crash. A traceback here buries the one line that matters.
        try:
            plan = analyze.plan(con, address)
        except analyze.GeocodeFailed as e:
            typer.echo(f"{e}. Try adding a city and state, or a nearby street number.", err=True)
            raise typer.Exit(1)
        typer.echo(json.dumps(plan.as_dict(), indent=2, default=str))

        if not confirm:
            typer.echo(f"\nneeds {plan.lookups_needed} lookups ({plan.lookups_left} left this month), used 0. "
                       "Re-run with --confirm to fetch.")
            raise typer.Exit(0)

        analyze.ensure_moisture(plan)
        analyze.fetch_samples(
            con, client, plan,
            on_point=lambda p: typer.echo(
                f"  point {p['sample_id']}: soil_usable={p['soil_usable']} "
                f"{(p['profile'].get('soil_map_unit_name') or {}).get('value')}"
            ),
        )

        samples = dal.location_samples(con, plan.location_id)
        ctx = AddressContext(
            con=con,
            mireye=MireyeToolWrapper(con, client, RunBudget(ceiling=0)),
            run_budget=RunBudget(ceiling=run_budget_ceiling),
            guidance_version=dal.latest_guidance_version(con),
            location=dal.get_location(con, plan.location_id),
            samples=samples,
            region_key=plan.region_key,
        )

        triage_out, results = asyncio.run(
            run_all_threats(ctx, tuple(t.strip() for t in threats.split(",") if t.strip()))
        )
        typer.echo(f"\ntriage: {triage_out.decision} — {triage_out.reason}")
        for threat, (ruling, _, skeptic_out) in results.items():
            cited = [c for c in ruling.decisive_evidence if c.sample_id is not None]
            typer.echo(
                f"\n[{threat}] {ruling.severity.upper()}  "
                f"({len(ruling.decisive_evidence)} claims, {len(cited)} point-anchored, "
                f"vetoed points: {skeptic_out.vetoed_sample_ids})"
            )
            typer.echo(f"  {ruling.explanation}")
            for u in ruling.unknowns:
                typer.echo(f"  unknown: {u}")

        ids = record_rulings(con, plan.location_id, ctx.guidance_version, results)
        con.commit()
        typer.echo(f"\nrecorded rulings {ids} for location {plan.location_id}")


@app.command()
def search_region(
    query: str,
    lookup_budget: int = 50,
    confirm: bool = typer.Option(False, help="Actually run the traversal. Without it, nothing is spent."),
    adjudicate: bool = True,
) -> None:
    """Adaptive regional search: find ground in a metro or county that is
    less likely to move, spending up to a ceiling and no further.

    The ceiling is enforced before each request, so an exhausted budget means
    the request was never sent. Partial results come back labelled as
    partial rather than silently truncated.
    """
    from pluvial.agents.region_search import adjudicate_survivors, run_region_search
    from pluvial.api.events import EventStream
    from pluvial.mireye.accounts import MireyeClientPool

    if not confirm:
        typer.echo(
            f"would search: {query!r} with a ceiling of {lookup_budget} lookups.\n"
            "Re-run with --confirm to spend."
        )
        raise typer.Exit(0)

    dal.init_db()
    stream = EventStream()

    async def emit(event) -> None:
        payload = event.payload
        if event.type == "cell_scored":
            score = payload["score"]
            typer.echo(
                f"  L{payload['level']} cell {payload['cell_id']} "
                f"({payload['lat']:.4f}, {payload['lon']:.4f}) "
                f"score={'—' if score is None else f'{score:.2f}'} "
                f"[{payload.get('soil_map_unit_name')}] {stream.lookups_spent} lookups"
            )
        elif event.type == "cell_subdivided":
            typer.echo(f"  subdividing L{payload['level']} cell (score {payload['score']:.2f})")
        elif event.type in ("message", "error"):
            typer.echo(f"[{event.type}] {payload.get('text') or payload.get('message')}")
        elif event.type == "ruling":
            typer.echo(f"    ruling {payload['threat']}: {payload['severity']}")

    async def go() -> None:
        with dal.connect(autocommit=True) as con, MireyeClientPool() as client:
            result = await run_region_search(con, client, query, lookup_budget, stream, emit)
            if result is None:
                return
            typer.echo(
                f"\nsearched {len(result.scored)} cells across {result.levels_completed} level(s); "
                f"spent {result.lookups_spent}/{result.lookup_budget} lookups; "
                f"exhausted_budget={result.exhausted_budget}"
            )
            for rank, sc in enumerate(result.survivors, 1):
                typer.echo(f"  survivor {rank}: {sc.cell.lat:.4f}, {sc.cell.lon:.4f} score={sc.score:.3f}")
            if adjudicate:
                summary = await adjudicate_survivors(con, client, result, stream, emit)
                typer.echo(f"\nadjudicated: {json.dumps(summary, indent=2, default=str)}")

    asyncio.run(go())


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8811) -> None:
    """Run the FastAPI backend."""
    import uvicorn
    uvicorn.run("pluvial.api.app:app", host=host, port=port, reload=True)


if __name__ == "__main__":
    app()
