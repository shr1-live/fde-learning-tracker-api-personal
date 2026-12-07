# Week 5, Days 1 to 5: Colab notebooks (capstone = Atlas)

Five notebooks for the Week 5 capstone days, in `docs/notebooks/`. They run the **Atlas** project (public repository `shr1-live/Atlas`, pinned to commit `feb9dcf1fa94ae59a978151c9be538c83454cec6`, which is on `main`). Each clones the repository and checks out the pinned commit. No key, no account, no model call. Outputs are not stored in the files.

| Notebook | What it shows |
|---|---|
| `week5-day1-capstone-discovery.ipynb` | Reads the real brief and checks it states the problem, the human gate, 8 out-of-scope lines and 21 MUST stories. Parses the 6 acceptance criteria (5 with a measurable number, 1 without; 2 NOT MEASURED). Traces 9 user stories to 12 named tests (found, not run). Counts 75 decision records, 9 "Proposed, owner to confirm". Parses the 21-risk register and 6 milestones. States that discovery was simulated and mentor review is still open. |
| `week5-day2-capstone-core-slice.ipynb` | Maps 9 layers of the leave slice, reads the data model (14 tables, 21 check constraints, 6 migrations) and the OpenAPI file (25 operations). Runs the real Python AI service in memory against 401, 403, 404, 409, 413, 415 and 422 cases. Runs the leave draft with a fake Core (`saved=false`). Core permission and validation rules are a Python copy checked against the expectations in the real .NET test file (read, not run). |
| `week5-day3-capstone-ai-integration.ipynb` | Runs the real eval runner: `gate=PASS`, 40 of 40 (true by construction: the fake model's script is built from each case's expected result). Bad model scripts drop the gate to 37 of 40. Nine guardrail scenarios (fake citation falls back to extractive, model error falls back, off-topic refused at the 0.60 gate, daily cap). The Gemini client is tested with a fake transport: temperature 0, output cap, retries, circuit breaker, key in a header not the URL. Real quality, latency and cost are NOT measured. |
| `week5-day4-capstone-hardening.ipynb` | Threat tests: 45 passed, 18 skipped. 14 attack probes behave as expected. Local in-process timing of 200 asks (median about 18 ms, p95 about 31 ms), labelled not a load test. Deploy readiness computed from files: 4 READY, 3 OPEN, 2 NOT PROVEN, verdict not ready to release. RUNBOOK has the 6 headings but no ready-to-run step for any of 13 known failure modes. Recovery drills for health and model outage. |
| `week5-day5-capstone-demo-handover.ipynb` | Seven demo scenes against the real AI service code. A scorecard of 24 acceptance criteria: 11 MET, 7 PARTLY, 6 NOT PROVEN, 0 FAIL (PARTLY = the AI-service half re-ran, the .NET or Postgres half cannot run here). Five project promises NOT PROVEN (hosted URL, video, real-model targets, green CI, rollback drill). Cost uses only repo numbers, no money figure. Handover: 84 references checked, 76 found; the 8 missing are things the pages say do not exist yet. |

## How it was verified (2026-12-07)
Simulated Colab on Windows: clean Python 3.12 virtual environments, each notebook executed top to bottom with `python -m jupyter nbconvert --to notebook --execute`, from an empty drive root (`subst`), so the notebook's own `git clone` ran for real.

| Notebook | Result | Run time | Assertions |
|---|---|---|---|
| Day 1 | exit 0, no error cell | 26 s | 32 |
| Day 2 | exit 0, no error cell | 32 s | 35 |
| Day 3 | exit 0, no error cell | 90 s | 56 |
| Day 4 | exit 0, no error cell | 140 s | 40 |
| Day 5 | exit 0, no error cell | 104 s | 50 |

## Problems in the Atlas docs found by the notebooks
- The OpenAPI file declares no 404, 409, 422 or 400 on the leave-request routes (the code returns them; only `API-CONTRACT.md` lists them).
- The web demo mode invents error codes the services never send (`already_decided`, `not_admin`, `stale_version`, `unsupported_file_type`).
- `ARCHITECTURE.md`, `API-CONTRACT.md`, `QA.md`, `RUNBOOK.md` and `w5d3.md` say the service builds no Gemini model; `service/main.py` builds one when `GEMINI_API_KEY` is set.
- `w5d5.md` says the Core API has no rate limit; `Limits.cs` sets 120 requests a minute. The Day 1 evidence page says 74 decision records and 8 proposed; the real counts are 75 and 9.

## Not verified
- **Not opened in real Google Colab.** The Open in Colab links use the `develop` branch and work only after merge.
- No real model, no deploy, no real users. The .NET API, the web app, Postgres, Docker and CI never ran in these notebooks; their facts are read from source or docs.
- Some printed tallies (readiness, the 13-row failure table, ADR counts) are specific to the pinned commit; changing the commit breaks their assertions.
