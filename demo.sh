#!/usr/bin/env bash
# Start Pluvial-AI on this Mac: Postgres check, packages, model check, then
# the backend on 127.0.0.1:8811 and the frontend on localhost:3000.
#
#   ./demo.sh           check everything, start both, open the browser
#   ./demo.sh --check   run the checks only
#
# Ctrl+C stops both. Keys stay in backend/.env and are never printed.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
ENV_FILE="$BACKEND/.env"
PG_FORMULA="postgresql@18"
PG_BIN="$(brew --prefix "$PG_FORMULA" 2>/dev/null)/bin"
DB_URL="postgresql://localhost:5432/pluvial"
TEST_DB_URL="postgresql://localhost:5432/pluvial_test"
API="http://127.0.0.1:8811"
WEB="http://localhost:3000"

CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

problems=0
ok()   { printf '  OK    %s\n' "$1"; }
fail() { printf '  FIX   %s\n        -> %s\n' "$1" "$2"; problems=$((problems + 1)); }

# Read one value from backend/.env without printing it.
env_value() { [ -f "$ENV_FILE" ] && grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | tr -d '"'"'"' ' || true; }

echo "Pluvial-AI checks"

# 1. Tools
command -v brew >/dev/null && ok "Homebrew" || fail "Homebrew is missing" "install it from https://brew.sh"
if [ -x "$PG_BIN/pg_isready" ]; then
  ok "$PG_FORMULA installed"
  if "$PG_BIN/pg_isready" -q -h localhost -p 5432; then
    ok "Postgres is running"
  else
    fail "Postgres is not running" "brew services start $PG_FORMULA"
  fi
else
  fail "$PG_FORMULA is not installed" "brew install $PG_FORMULA && brew services start $PG_FORMULA"
fi
command -v uv >/dev/null && ok "uv $(uv --version | cut -d' ' -f2)" || fail "uv is missing" "brew install uv"
if command -v node >/dev/null; then
  major="$(node -p 'process.versions.node.split(".")[0]')"
  [ "$major" -ge 20 ] && ok "Node $(node --version)" || fail "Node $(node --version) is too old" "brew install node"
else
  fail "Node is missing" "brew install node"
fi

# 2. Keys (presence only; values are never printed)
if [ ! -f "$ENV_FILE" ]; then
  cp "$BACKEND/.env.example" "$ENV_FILE"
  echo "  made backend/.env from .env.example"
fi
[ -n "$(env_value MIREYE_API_KEY_1)" ] && ok "MIREYE_API_KEY_1 is set" \
  || fail "MIREYE_API_KEY_1 is empty in backend/.env" "copy your key from mireye.com, then: printf 'MIREYE_API_KEY_1=%s\\n' \"\$(pbpaste)\" >> backend/.env"
[ -n "$(env_value LLM_API_KEY)" ] && ok "LLM_API_KEY is set" \
  || fail "LLM_API_KEY is empty in backend/.env" "make a key at https://aistudio.google.com/apikey, copy it, then: printf 'LLM_API_KEY=%s\\n' \"\$(pbpaste)\" >> backend/.env"

if [ "$problems" -gt 0 ]; then
  echo "$problems item(s) to fix first."
  exit 1
fi

# 3. Databases (first run only)
for db in pluvial pluvial_test; do
  if ! "$PG_BIN/psql" -h localhost -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1; then
    "$PG_BIN/createdb" -h localhost "$db" && echo "  made database $db"
  fi
done
ok "databases pluvial and pluvial_test"

# 4. Packages
(cd "$BACKEND" && uv sync -q) && ok "backend packages" || { fail "uv sync failed" "cd backend && uv sync"; exit 1; }
if [ ! -d "$FRONTEND/node_modules" ]; then
  (cd "$FRONTEND" && npm ci --silent) || { fail "npm ci failed" "cd frontend && npm ci"; exit 1; }
fi
ok "frontend packages"

export DATABASE_URL="${DATABASE_URL:-$(env_value DATABASE_URL)}"
export DATABASE_URL="${DATABASE_URL:-$DB_URL}"
(cd "$BACKEND" && uv run python -c "from pluvial.memory import dal; dal.init_db()") \
  && ok "database schema" || { fail "schema setup failed" "check DATABASE_URL in backend/.env"; exit 1; }

# 5. Model check per model: a streamed run, two tool calls in one turn, one typed answer
(cd "$BACKEND" && uv run pluvial check-model) || {
  fail "the model check failed" "check LLM_API_KEY and the LLM_MODEL_* names in backend/.env"
  exit 1
}
(cd "$BACKEND" && uv run pluvial lookups)

if [ "$CHECK_ONLY" -eq 1 ]; then
  echo "All checks passed."
  exit 0
fi

# 6. Start
for port in 8811 3000; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is in use. Stop the program that uses it (lsof -nP -iTCP:$port) and run ./demo.sh again."
    exit 1
  fi
done

pids=()
stop() {
  echo
  echo "Stopping."
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null; done
  wait 2>/dev/null
  exit 0
}
trap stop INT TERM

(cd "$BACKEND" && exec uv run uvicorn pluvial.api.app:app --host 127.0.0.1 --port 8811) &
pids+=($!)
for _ in $(seq 1 60); do
  curl -sf "$API/healthz" >/dev/null && break
  sleep 0.5
done
curl -sf "$API/healthz" >/dev/null || { echo "The backend did not start. Read the lines above."; stop; }

(cd "$FRONTEND" && exec npm run dev -- --hostname localhost --port 3000) &
pids+=($!)
for _ in $(seq 1 120); do
  curl -sf "$WEB" >/dev/null && break
  sleep 0.5
done

echo "Pluvial-AI is running at $WEB/address  (Ctrl+C stops it)"
open "$WEB/address" 2>/dev/null || true
wait
