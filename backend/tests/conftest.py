"""Shared test fixtures.

Tests that touch the memory store use their own database, TEST_DATABASE_URL
(default: the local `pluvial_test` database that ./demo.sh --check creates),
never the app's database. For the whole test session DATABASE_URL points at
it too, so code that opens its own connection (the lookup ledger, the point
cache) lands in the test database.

Without a reachable test database the database tests are skipped, unless
PLUVIAL_REQUIRE_DB=1 (set in CI), where they fail instead: a skipped test
is not a passed test.
"""
from __future__ import annotations

import os

import psycopg
import pytest
from psycopg.rows import dict_row

from pluvial.memory import migrations
from pluvial.memory.dal import SCHEMA_PATH

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or "postgresql://localhost:5432/pluvial_test"

# Tests never read backend/.env: no real key can reach a test or a recording.
for _name in ("LLM_API_KEY", "MIREYE_API_KEY_1", "MIREYE_API_KEY_2", "MIREYE_API_KEY_3", "OPENAI_API_KEY"):
    os.environ.pop(_name, None)

MEMORY_TABLES = [
    "segments", "moisture_history", "complaints", "verdicts",
    "outcomes", "calibration", "precedents",
    "locations", "location_samples", "threat_rulings",
    "region_searches", "region_cells",
    "mireye_lookups", "mireye_point_cache", "geocode_cache",
    "location_plans", "saved_runs",
]

_schema_ready = False


def _database_or_skip() -> None:
    global _schema_ready
    if _schema_ready:
        return
    try:
        con = psycopg.connect(TEST_DATABASE_URL, connect_timeout=3)
    except psycopg.OperationalError as e:
        if os.environ.get("PLUVIAL_REQUIRE_DB") == "1":
            pytest.fail(f"test database not reachable: {e}")
        pytest.skip("no test database (set TEST_DATABASE_URL or run ./demo.sh --check)")
    with con:
        con.execute("DROP SCHEMA public CASCADE")
        con.execute("CREATE SCHEMA public")
        con.execute(SCHEMA_PATH.read_text())
        migrations.apply_all(con)
    _schema_ready = True


@pytest.fixture()
def database_url(monkeypatch):
    _database_or_skip()
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    with psycopg.connect(TEST_DATABASE_URL) as con:
        con.execute(f"TRUNCATE {', '.join(MEMORY_TABLES)} RESTART IDENTITY CASCADE")
    return TEST_DATABASE_URL


@pytest.fixture()
def db(database_url):
    con = psycopg.connect(database_url, row_factory=dict_row)
    try:
        yield con
    finally:
        con.close()
