# Pluvial-AI: notes for coding agents

A local-only app on the owner's Mac: FastAPI backend (`backend/`, Postgres),
Next.js frontend (`frontend/`, see `frontend/AGENTS.md`), started with
`./demo.sh`. Read `docs/PRD.md` and `docs/learning/` before a change.

## Merge rights

Owner granted merge rights to the orchestrator session on 2026-12-16. The orchestrator reviews and merges PRs; build sessions do not merge.

## Rules

- Commits under the owner's git identity only, with no tool attribution in
  commit messages, PR titles or PR text.
- One branch and one PR per change, cut from the latest `origin/main`. CI
  (backend, frontend, report) must be green.
- $0 to run: no live Mireye fetch in tests or checks (use
  `backend/tests/fixtures` and saved runs); few Gemini calls.
- Never print `backend/.env`. Tests never read it.
- Every API endpoint has a row in `docs/security/endpoints.md` and a test for
  each rule in that row.
- Laptop only: no mobile layout work.

## Checks

```bash
cd backend && uv run ruff check . && uv run pytest -q
```

```bash
cd frontend && npm run lint && npm test && npm run build
```
