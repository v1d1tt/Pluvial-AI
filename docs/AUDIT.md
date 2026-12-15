# Pluvial-AI upgrade audit (2026-12-16)

Stage 1 of the upgrade. Nothing was spent and no code was changed. Facts come from the code, the git log and Mireye's public pages, read on 2026-12-16.

## 1. What works

| Check | Result | How it was checked |
|---|---|---|
| Backend install | Works | `uv sync` |
| Offline tests | 91 pass | `pytest --noconftest`, no keys, no database |
| Database tests | 9 error, 5 not run | Need `DATABASE_URL` (Postgres). Not a code fault. |
| Frontend build | Works | `npm run build`; routes `/`, `/address`, `/board`, `/lookup`, `/case/[id]` |
| Server start | Fails without a database | `app.py` startup calls `dal.init_db()`, which reads `DATABASE_URL` |

## 2. What is lost

- The Neon database (owned by a teammate's account) is not reachable. It held the 311 complaints, the 990-segment Mireye soil profile, all verdicts and the address runs.
- The original repo `Rudransh-1508/Pluvial-AI` has no data either: `data/`, `*.db` and `*.duckdb` are in `.gitignore`. Its `main` has one extra file, `Pluvial-AI.docx` (not read).
- The free inputs can be rebuilt: Houston 311 extracts, the Geofabrik Texas OSM file, NOAA NCEI and US Drought Monitor.

## 3. Mireye: pricing changed since the hackathon

At the hackathon (`mireye-du-build-brief.md`): Build plan, 25,000 credits per person per month, 1 credit per field per location. One address (9 points x 23 fields) = 207 credits.

Now (mireye.com/pricing and `GET /v1/meta/fields`, API version 0.20.0):

- Fetch is billed per location, not per field. All 403 fields list `price_usd: "0.00"` per location, under contract `earth-public-fetch-v1`.
- Free plan: $10 welcome balance (once, never expires), 500 free Fetch and Geocode lookups a month, 20 calls a minute.
- After the free lookups, Fetch is $0.01 per location.
- Estimate for one address (9 locations): 9 free lookups, so about 55 addresses a month free, then $0.09 each. The $10 balance covers about 1,000 more locations.
- **Confirmed with the owner's key (2026-12-16):** `POST /v1/fetch/quote` for the 23 fields at 9 locations returned `price_per_location_usd: "0.00"`, `price_total_usd: "0.00"` and the message that the quote "does not count your remaining free lookups". `GET /v1/meta/plans`: Free plan = 500 lookups per UTC calendar month, counted per location, shared by fetch, fetch_batch, fetch_runs and geocode; past them $0.01 per Fetch location from the wallet; 20 requests a minute. No endpoint for the remaining balance was found (`/v1/account`, `/v1/usage`, `/v1/balance`, `/v1/me` return 404).

## 4. Risks found

1. **The spend guard is off (confirmed).** `client.py` `_extract_credits()` reads `credits`, `total_credits`, `cost_credits` or `price_credits`. The new quote has none of them, so it returns `None` and `quote_then_fetch_batch()` skips the ceiling check. `analyze.py:112`, `wrapper.py:69`, `orchestrator.py:217`, `region_search.py:130` fall back to "fields x locations" (207 for an address), which no longer matches the bill. The quote is also always $0.00 inside the free tier, so it cannot warn when the 500 free lookups run out. The guard must count locations per month itself.
2. **Showing Mireye data on a public site.** Pricing FAQ: "Self-serve plans are for your own use. Showing Mireye data inside your own product is Enterprise." The terms restrict "Licensed Property Data" (parcels, owners, boundaries) in Schedule A and say open-data terms still govern open-data material. The 23 fields come from public datasets, not parcels. The two texts do not fully agree. Replay mode shows Mireye responses to the public, so this needs a written answer from Mireye, or the public data must come from the original public sources.
3. **The UI says "credits".** `AddressConsole.tsx` and `ChatComposer.tsx` show `quoted_credits`. The unit is now locations or USD.
4. **No LLM without paid keys.** All agents use `gpt-4o` or `gpt-4o-mini` through the OpenAI Agents SDK, with typed output (`output_type`) and 7 tools in `address_tools.py`.
5. **Open API.** CORS allows all origins and no endpoint has auth or rate limits (`app.py`). Fine on a laptop; not for a public site with visitor keys.

## 5. Free sources for the 23 fields

Every field Pluvial fetches comes from a public dataset (the `source` value in `/v1/meta/fields`):

| Source | Fields |
|---|---|
| USDA SSURGO | soil_shrink_swell_class, soil_available_water_capacity, soil_drainage_class, soil_map_unit_name, soil_erodibility_k_factor, soil_hydrologic_group |
| USDA STATSGO | bedrock_depth_cm |
| USGS karst map | in_karst_area, karst_exposure_class |
| US Drought Monitor | drought_category (the project already syncs USDM itself) |
| Overture Places / Transportation | nearest_school_distance_m, nearest_hospital_distance_m, nearest_major_road_class |
| Census (TIGERweb, tract, ACS) | housing_units_within_1km, tract_population, county_median_household_income |
| EPA water system areas | public_water_system_population_served, water_system_name, within_water_service_area |
| USGS 3DEP | elevation |
| USGS NWIS | the 3 nearest_usgs_gage fields |

Mireye joins 9 sources in one call. Replacing it means 9 integrations. The soil fields (SSURGO, one API) matter most to the rulings. Access methods and limits for each source are not checked yet.

## 6. README claims that are now wrong

- "A single address costs 207 credits" and "Build plan allows 25,000 credits a month": Mireye pricing changed (section 3).
- "81 tests": 105 tests are collected now.
- "Nothing is precomputed and nothing is cached": will change if replay mode and caching are chosen.
- Setup asks for `OPENAI_API_KEY` and 3 Mireye keys "one per team member": will change with bring-your-own-keys.
- "Current status" section: describes the hackathon state with the Neon data.

## 7. Authorship

`git log` authors: Rudransh (40 commits), Vidit Arora / 18Vidit (3), Ishansh Sharma (1). The README, About and LinkedIn text must say "team of 3" and describe the owner's part honestly. The owner should say which parts he built.

## 8. License

No `LICENSE` file. The repo has 3 authors, so a license needs their agreement, or the owner can leave it unlicensed.

## 9. Open questions for the owner

1. Run one free Mireye quote with your key to confirm the new per-location price?
2. Ask Mireye in writing about showing public-source fields in a public demo, or move the public data to the original sources?
3. Which parts of the code did you build?
4. License: skip, or ask the teammates?
