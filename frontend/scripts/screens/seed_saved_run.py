"""Put the recorded Brenham run into the local database as a saved run.

The screenshot script needs one saved run to play. This reads the test
fixture (a real run recorded on 2026-12-16) and inserts it once into the
`saved_runs` table of the local Postgres. It spends no Mireye lookups and
calls no model. Run it again and it does nothing.

    python3 frontend/scripts/screens/seed_saved_run.py
"""

import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "src/lib/__fixtures__/saved-run-brenham.json"
DB = os.environ.get("DATABASE_URL", "postgresql://localhost:5432/pluvial")


def psql(sql: str) -> str:
    out = subprocess.run(
        ["psql", DB, "-Atq", "-v", "ON_ERROR_STOP=1"],
        input=sql, capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


def main() -> None:
    run = json.loads(FIXTURE.read_text())
    if psql(f"select count(*) from saved_runs where started_at = '{run['started_at']}';") != "0":
        print("saved run already there")
        return

    def lit(value: object) -> str:
        text = value if isinstance(value, str) else json.dumps(value)
        return "'" + text.replace("'", "''") + "'"

    run_id = psql(
        "insert into saved_runs (location_id, label, query_text, model, started_at, duration_ms,"
        " status, lookups_spent, plan_json, events_json) values ("
        f"{int(run['location_id'])}, {lit(run['label'])}, {lit(run['query_text'])}, {lit(run['model'])},"
        f" {lit(run['started_at'])}, {int(run['duration_ms'])}, {lit(run['status'])},"
        f" {int(run['lookups_spent'])}, {lit(run['plan'])}::jsonb, {lit(run['events'])}::jsonb)"
        " returning run_id;"
    )
    print(f"saved run {run_id} added")


if __name__ == "__main__":
    main()
