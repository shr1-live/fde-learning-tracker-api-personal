# Week 4, Days 1 to 5: Colab notebooks

Five notebooks for the Week 4 practical days, in `docs/notebooks/`. Like Week 3, they run the **Atlas** project (public repository `shr1-live/Atlas`, pinned to commit `15e0251cffe974fea62ae87d30f876556ca879ff`, branch `integration/week3-clean`). Each clones that repository and checks out the pinned commit. No key, no account, no model call. Outputs are not stored in the files.

| Notebook | What it shows |
|---|---|
| `week4-day1-agentic-coding.ipynb` | The eight habits on a throwaway local clone: map the repo, print a plan first, make a two-line bounded change, read `git diff`, run the MCP tests (86 passed before, 87 after one added test), commit in two steps, then an out-of-plan change that turns the tests red (2 failed) and is undone with `git revert` (87 passed). A table of human gates is checked against the real `CLAUDE.md` rules. |
| `week4-day2-context-engineering.ipynb` | Measures the real context files (10 files, about 4,407 estimated tokens) and checks them. A stale-path detector over 131 paths finds `evals/baseline.json` and `data/synthetic/` as missing. A possible conflict is shown for a human to read (`git switch` ban versus one branch per ticket). A secret scan finds 0 in the real files and fires on 3 planted fakes. The with-and-without comparison is a scripted lookup (6 of 6 versus 0 of 6, true by construction, said so in the notebook). |
| `week4-day3-skills-subagents-mcp.ipynb` | Inventory of 5 agents, 4 commands, 3 hooks and 7 deny rules. States plainly that `.claude/skills` does not exist (2 draft skills only, in `owner-install/`). A least-privilege rule passes on the real files and fails on a bad copy. Runs the 3 hooks as programs (10 cases, repeatable). Starts the Week 3 MCP server in memory: 3 read-only tools, 3 write attempts refused. A report validator accepts 1 good report and rejects 6 bad ones. |
| `week4-day4-ai-qa-review.ipynb` | Reads the real `qa-review-w3.md` (9 findings). Reproduces finding 1 first (three impossible leave drafts come back `done` on a copy without the fix, `refused` on the real code), then shows the regression test passing on the real code (3 passed) and failing on the copy (3 failed). A partial AI fix is rejected (2 failed, 1 passed). Triage checker: confirmed, not reproduced, rejected. `compileall` passes, pyflakes finds 2 unused imports, 0 dangerous calls, `pytest -m threat` 45 passed 18 skipped. Finds a real gap: `ai/requirements.lock` does not exist, so the CI `pip-audit` step is skipped. |
| `week4-day5-production-delivery.ipynb` | Runs the real AI service in-process: `/health/live` and `/health/ready` 200; with the store failing, ready 503 and live 200, no error text leaked. Request log has 18 fixed fields and no question text. Four wrong environment sets fail fast. Secret scan: 0 hits in 8 real files. Reads `render.yaml` and the Dockerfile (multi-stage, non-root, health probe, base image is a tag not a digest). A mini pipeline: eval gate `PASS` exit 0, broken copy `FAIL` exit 1 and the deploy step skipped. Rollback drill with git: green, red after a bad commit, green after `git revert`. |

## How it was verified (2026-12-07)
Simulated Colab on Windows: clean Python 3.12 virtual environments, each notebook executed from top to bottom with `python -m jupyter nbconvert --to notebook --execute`, in an empty drive root (`subst`), so the notebook's own `git clone` ran for real.

| Notebook | Result | Run time |
|---|---|---|
| Day 1 | exit 0, no error cell, 26 assertions passed | 108 s |
| Day 2 | exit 0, no error cell, 19 assertions passed | 39 s |
| Day 3 | exit 0, no error cell, 25 assertions passed | 86 s |
| Day 4 | exit 0, no error cell, all assertions passed | 67 s |
| Day 5 | exit 0, no error cell, all assertions passed | 83 s |

## Not verified
- **Not opened in real Google Colab.** The Open in Colab links use the `develop` branch and only work after the files are merged there.
- No real model ran. Skills, subagents and model behaviour are explained, not shown. The Day 3 delegated reports are hand-written, so the validator checks shape and file facts, not whether a finding is right.
- Day 2 token counts are estimates (characters divided by 4); the 200,000-token window is an assumed value.
- Day 4: finding 2 (a manager seeing Approve on her own request) is a web test and is only read, not run. `pip-audit` was not run; its report is read.
- Day 5: Docker was never built or run and nothing was deployed. The CI workflows are read, not run. The request log is in memory, and the readiness check used a fake store, not Postgres. Monitoring is explained only.
