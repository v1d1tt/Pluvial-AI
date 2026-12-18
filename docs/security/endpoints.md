# API endpoints

The app runs only on the owner's Mac. The backend binds to `127.0.0.1:8811`, so nothing outside the Mac can reach it. CORS lets in only `http://localhost:3000`, so other web pages open in the same browser cannot read the answers (`test_cors_*`). There are no user accounts. That is why every row below says "local". `test_every_endpoint_has_a_row` fails when a route has no row here.

"Spends" means it uses Mireye lookups (500 free a UTC month) or model calls (Gemini free tier). Every Mireye fetch goes through `MireyeClient`, which reserves the lookups in the monthly ledger first and refuses past `MIREYE_MONTHLY_LIMIT` (default 450). No GET route spends anything.

| Method | Path | Caller | Input (checked on the server) | Output | Spends | Limits | Tests |
|---|---|---|---|---|---|---|---|
| POST | /analyze/plan | local | `address`: 3-200 chars | plan, `lookups_needed`, `lookups_left`, `lookups_limit` | no Mireye; 1 cached Nominatim call | Nominatim 1 req/s, cached | `test_an_overlong_address_is_refused_before_any_work`, `test_a_recorded_address_run_completes_and_the_rerun_is_free` |
| POST | /analyze/run | local | `location_id`: int, must come from a plan not yet fetched | SSE event stream; the stream is also saved as a saved run | up to 9 lookups (cached points use none); about 20 model calls | monthly limit; model check before the first run; a plan is fetched once; one run per plan at a time (advisory lock) | `test_routes_that_fetch_do_not_answer_get`, `test_a_fetch_past_the_monthly_limit_is_refused_before_any_request`, `test_a_recorded_address_run_completes_and_the_rerun_is_free`, `test_a_ruled_plan_cannot_run_again`, `test_a_plan_that_is_running_elsewhere_is_refused_without_a_fetch` |
| GET | /analyze/{location_id} | local | `location_id`: int only (`/analyze/run` gives 405, not this route) | location, phase (planned, fetched or ruled), samples, rulings | no | - | `test_routes_that_fetch_do_not_answer_get`, `test_a_plan_moves_from_planned_to_ruled_and_the_api_says_so` |
| POST | /chat | local | `session_id` 1-100 chars, `location_id` int, `message` 1-2000 chars | SSE event stream | model calls only; a tool that wants ground puts up a quote and stops | input caps | `test_an_overlong_chat_message_is_refused` |
| POST | /chat/confirm | local | `session_id`, `pending_id` of a quote this server made; used once | SSE event stream | 1 lookup (sample point) or up to 100 (region search) | monthly limit; region search capped at 100 | `test_routes_that_fetch_do_not_answer_get`, `test_every_route_that_can_fetch_is_post_only` |
| POST | /reprofile/{segment_id} | local | `segment_id`: int | segment profile | 1 lookup | run ceiling + monthly limit | `test_every_route_that_can_fetch_is_post_only` |
| GET | /runs | local | - | the 100 newest saved runs: id, address, model, start time, length, status, lookups, event count (no events) | no; Postgres only | 100 rows | `test_a_live_run_is_saved_with_every_streamed_event`, `test_reading_saved_runs_needs_no_network_and_no_keys` |
| GET | /runs/{run_id} | local | `run_id`: int only (other text gives 404) | one saved run: the list fields, the plan, every event with its time offset | no; Postgres only | - | `test_a_live_run_is_saved_with_every_streamed_event`, `test_an_unknown_run_is_404`, `test_reading_saved_runs_needs_no_network_and_no_keys` |
| GET | /healthz | local | - | `{"ok": true}` | no | - | used by `./demo.sh` |
| GET | /lookups | local | - | `used`, `limit`, `left` this month | no | - | `test_a_fetch_inside_the_limit_is_counted_per_location` (same ledger) |
| GET | /queue | local | `limit`: int | Houston board cards | no | - | - (read-only board, slice 3) |
| GET | /segments/{segment_id} | local | `segment_id`: int | segment, complaints, verdicts | no | - | - (slice 3) |
| GET | /lookup | local | `address`: text | nearest segment and verdicts | 1 Nominatim call | - | `test_api_lookup.py` |
| GET | /stats | local | - | counters and eval summary | no | - | - (slice 3) |
| GET | /verdicts | local | `limit`: int | verdict list | no | - | - (slice 3) |
| GET | /verdicts/{verdict_id} | local | `verdict_id`: int | one case file | no | - | - (slice 3) |

## Other rules

- **Keys:** only in `backend/.env` (git-ignored). Tests remove them from the environment. A failed model check or Mireye retry never shows a key (`test_a_failed_model_check_does_not_show_the_key`, `test_mireye_retries_and_errors_do_not_show_the_key`). The Mireye key goes only in the Authorization header (`test_the_mireye_key_is_sent_only_as_a_header`). CI builds the frontend with canary keys in the environment, and `npm run check:secrets` fails if any key value is in `.next/static`.
- **SQL:** every query uses psycopg parameters; no SQL is built from input.
- **Saved runs:** a saved run holds the events the browser already got: addresses, Mireye values and rulings, never a key or a request header (`test_a_live_run_is_saved_with_every_streamed_event` compares the saved events with the streamed ones). They stay in the local Postgres. An exported run is a file the owner chose to save.
- **Errors:** errors reach the page as short `error` events, with no stack traces.
- **Dependencies:** `pip-audit` and `npm audit --audit-level=high` run in CI; Dependabot opens weekly updates, and patch and minor updates merge themselves after CI passes.
- **Open (stage 10 review):** a prompt-injection screen on chat input and on Mireye text fields; rate limits per route (the backend is local-only, so the monthly lookup limit is the cost cap for now).
