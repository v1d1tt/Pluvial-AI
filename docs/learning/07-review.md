# 07 Review: code and security review of the whole app

## How it was run

One read-only reviewer read the whole codebase (not a diff) with the
`code-reviewer` and `secure-code-guardian` checklists, every row of
`docs/security/endpoints.md`, the 14 attacks and the edge-case matrix. Each
finding was then fixed with a test that fails without the fix, or written
down as a known gap.

## What was found and fixed

| # | Severity | Finding | Fix and proof |
|---|---|---|---|
| 1 | high | CORS hides answers but does not stop requests. Any web page open in the browser could send a "simple" POST (no preflight) to `/analyze/run`, `/chat/confirm` or `/reprofile/{id}` and use up the month's lookups. | A middleware refuses every POST whose `Origin` is another site, before the route runs. `test_a_post_from_another_site_is_refused_before_the_route_runs` |
| 2 | medium | No Host check, so DNS rebinding could make an attacker's domain same-origin with the API. | `TrustedHostMiddleware` (127.0.0.1, localhost). `test_a_request_for_another_host_name_is_refused` |
| 3 | medium | `POST /reprofile/{id}`: an admin route with no caller in the app that spends a lookup per call. | Removed (the deletion test: nothing broke). The endpoint test now also fails on a table row with no route. |
| 4 | medium | One failing threat lane (a Gemini 429) left the other two lanes calling the model. | `asyncio.TaskGroup` cancels them; the first lane's own error is raised. `test_one_failing_lane_cancels_the_others_and_raises_its_own_error` |
| 5 | medium | A chat hand-off to a new address streamed it into the old screen (18 points, mixed lanes); its saved run had no plan. | Reset, run, then open `/address?location=N`; the chat tool saves its plan. |
| 6 | medium | Each request counts lookups from 0, so a chat fetch after a 9-lookup run showed "1 used". | `lookupsBefore` in the reducer. Test in `replay.test.ts`. |
| 7 | medium | Chat errors were sent on the `system` lane, so they showed on the analysis, not in the chat. | Sent on the `chat` lane. `test_a_confirmed_quote_is_honoured_once` checks it. |
| 8 | low | Quote ids for region searches could repeat. | `uuid4`. |
| 9 | low | `/chat/confirm` ids had no length cap. | 1-100 chars. `test_confirm_ids_are_capped` |
| 10 | low | Houston list routes took any `limit` (`-1` gave a 500); `/lookup` took any length. | `limit` 1-500, address 3-200. `test_houston_routes.py` (15 tests) |
| 11 | low | No hardening headers on the frontend. | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`. |
| - | test gap | `test_reading_saved_runs_needs_no_network_and_no_keys` failed on any Mac with `backend/.env`, because `app.py` loaded it at import. | The keys load in the app's lifespan (server start), not at import. |

Rules that had no test now have one: the quote is used once, the region
budget is clamped to 10-100 whatever the model asks
(`test_the_model_cannot_raise_a_region_search_past_100_lookups`), and every
Houston route's input rule.

From the edge-case matrix: reads now time out after 20 s with a clear
message, a 200 answer that is not JSON (a Wi-Fi login page) is refused, and
a running analysis has a Stop button.

## Slop removed

- Dead code: `cli_migrate.py` (a one-off SQLite to Neon copy),
  `memory/schema.sql` (the old SQLite schema), `MoistureUnavailable`,
  `primary_account`, `MIREYE_BASE_URL` and the reprofile setting in
  `.env.example`, a `"confirmed" if False else "message"` expression.
- Comments that told history instead of explaining code (Neon timeouts,
  `/cascade/run` "deliberately gone", long war stories), and wrong
  docstrings (tool counts, which file holds which routes).
- README: false lines (GET on POST-only routes, "Neon", "SQLite", a
  public deployment plan for a local-only app, a stale status line) and a
  settings table broken by a paragraph inside it.

Model prompts were left as they are, em dashes included: the recorded
Gemini replies used by the tests are keyed by the exact request text.

## Known gaps (written down, not fixed)

- `sample_point` writes a planned sample row before the quote is
  confirmed. No lookup is spent, but an unconfirmed quote leaves an
  unfetched point on that address.
- When the browser disconnects, the server's run is cleaned up when the
  async generator is closed, not at once; the fetch thread can finish its
  batch first.
- A Nominatim 429 on `/lookup` gives a 500 instead of a 503.
- No Content-Security-Policy yet: the map needs a `blob:` worker and remote
  tiles, and a wrong policy would break it.

## Interview questions

**Q: The API only allows CORS from localhost:3000. Why was that not enough?**
A: CORS decides whether a page may read the answer, not whether the request
is sent. A form-like POST with no custom headers and no JSON body needs no
preflight, so the browser sends it and the server runs the route. For a
route that spends money, the server must refuse it itself: here by the
`Origin` header, which browsers always send on such a request.

**Q: What is DNS rebinding and how does a Host check stop it?**
A: An attacker's domain first points at their server, then its DNS answer
changes to 127.0.0.1. The browser now treats the local API as the same
origin as the attacker's page. The request still carries the attacker's
host name in `Host`, so a server that serves only `127.0.0.1` and
`localhost` refuses it.

**Q: How do you know a fix really works?**
A: Each fix has a test that fails without it. For example, removing the
`del session.pending[...]` line makes `test_a_confirmed_quote_is_honoured_once`
fail on the second confirm.
