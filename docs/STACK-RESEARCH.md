# Pluvial-AI stack research (2026-12-16)

Stage 4 input. Research by two worker agents, spot-checked. "Unverified" means a web summary only.

Note: on 2026-12-16 the owner chose a local-only app with Mireye as the only data source. Sections 1 (public sources) and 3 (hosting) are kept as a record of the options and are not used by the PRD.

## 1. Public data sources (test point: Houston, 29.7604, -95.3698)

| Fields | Source and access | Auth | Checked | Verdict |
|---|---|---|---|---|
| 6 soil fields | USDA Soil Data Access, POST `sdmdataaccess.sc.egov.usda.gov/Tabular/post.rest`, `SDA_Get_Mukey_from_intersection_with_WktWgs84`, dominant component by `comppct_r` | None | Yes, 200 in 3.5 s; re-checked at Brenham TX: "Klump loamy sand", 85%, hydgrp B, well drained | Use direct. AWC, K factor and shrink-swell need `chorizon` joins (not tested). Shrink-swell class must be mapped from linear extensibility. |
| bedrock_depth_cm | STATSGO2 via SDA | None | Partly: the point function returns SSURGO only | Use SSURGO `corestrictions` depth, or a coarse STATSGO value. Medium work. |
| 2 karst fields | USGS OFR 2014-1156 karst map | None | No: download page gave 403 | Hard: one-time download (about 269 MB, unverified), simplify to a small file, look up locally. |
| drought_category | US Drought Monitor | None | County API: yes. The repo's `usdm.py` point query URL returned 400 | Use the repo's sync after fixing or confirming its URL. |
| elevation | USGS 3DEP EPQS `epqs.nationalmap.gov/v1/json` | None | Yes, 200 in 6.3 s | Use direct, cache it. |
| 3 gage fields | USGS Water Data OGC API v1 (`api.waterdata.usgs.gov/ogcapi/v1`) | None (free api.data.gov key raises limits) | Yes | Use direct. Legacy `waterservices` is retired in Q1 2027: do not use it. |
| 3 water system fields | EPA Water System Boundaries (ArcGIS FeatureServer) | None | Yes, 200 in about 1 s (re-checked) | Use direct. Filter on `Feature_Type`. |
| tract population, county income | Census ACS 5-year API | **Free key required** (since June 2026) | Key requirement confirmed (302 without key) | Use direct. The owner registers a free key. |
| housing units within 1 km | TIGERweb 2020 blocks (HU100) | None | No: timed out from here | Unverified. Fallback: preprocessed block file. |
| school, hospital | NCES EDGE school locations (REST); CMS or HIFLD hospital file | None | Schools: yes. Hospitals: no | Use NCES; hospitals from a downloaded file. Overture was slow and noisy. |
| major road class | TIGER primary/secondary roads, preprocessed | None | No | Use a small local file. Overture roads took about 81 s per query. |

Order to build: USGS gages, EPA water, USDA soil, 3DEP, NCES schools, USDM, Census (after the key), roads and hospitals (preprocessed), karst (preprocessed).

## 2. Fresh tech scan (last 6 months)

- OpenAI Agents SDK: stable 0.27.0 (2026-12-09); 1.0 alpha is breaking, so pin 0.27.x. For non-OpenAI providers use Chat Completions (`OpenAIChatCompletionsModel` with a per-request `AsyncOpenAI(base_url, api_key)`) and turn tracing off. LiteLLM path is beta. Some providers reject JSON-schema output.
- PydanticAI 2.x (2.81.0, 2026-12-11): typed outputs, many providers, output repair hooks. Fallback if Gemini structured output is flaky with the Agents SDK. Means rewriting the cascade.
- Gemini free tier (AI Studio): OpenAI-compatible endpoint supports tools and structured output (beta). Free-tier content may be used by Google and read by reviewers: state this in the UI. Rate limits are shown only in the owner's AI Studio dashboard.
- Evals: a pytest backtest with recorded JSON runs is enough. Inspect AI (UK AISI) is an option if a log viewer is wanted.
- Geodata: DuckDB spatial to preprocess roads, hospitals and karst into small files. PMTiles (npm `pmtiles` 4.4.1) for static map layers if needed.
- System 1 typed models (Jev, OpenJev): not worth it here (paid or unverified).

## 3. Hosting and database (free tiers, from provider pages)

| Option | Key limits | Card |
|---|---|---|
| Render free web service | Sleeps after 15 min idle, about 1 min wake, 512 MB RAM, 750 h/month. SSE timeout not documented: must test a 5-minute stream | No |
| Google Cloud Run | Large free allowance, long requests, scales to zero | Yes, billing account (overage is billed) |
| Vercel Hobby (Python) | 300 s max duration, non-commercial | No |
| Fly.io, Koyeb, Railway, HF Spaces | No real free compute, or unreliable for new accounts | - |
| Neon free Postgres | 1 GB, 100 CU-hours/month, scale to zero, no expiry | No |
| Supabase free | 500 MB, paused after 1 week idle | No |
| Render free Postgres | Expires after 30 days | No |

## 4. Owner-only steps found

- Register a free Census API key.
- Check the Gemini free-tier limits in the AI Studio dashboard.
- Create own accounts for the chosen host and database.
