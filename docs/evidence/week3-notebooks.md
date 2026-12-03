# Week 3, Days 1 to 5: Colab notebooks

Five notebooks for the Week 3 practical days, in `docs/notebooks/`. They run the **Atlas** project code (public repository `shr1-live/Atlas`, pinned to commit `997db10f04c7dc5c1201ac96c7bf8cf784fbe72e`, branch `integration/week3-clean`). Every notebook clones that repository, checks out the pinned commit and installs `mcp==1.30.0 pydantic anyio pytest` (pytest only because the project's test fixtures import it). The Day 4 notebook also installs `fastapi httpx python-multipart pyjwt[crypto] cryptography pypdf defusedxml`, which the AI service threat tests import. No key, no account, no model call. Outputs are not stored in the files.

| Notebook | What it shows |
|---|---|
| `week3-day1-mcp-server.ipynb` | MCP words (host, client, server, tool; resources and prompts only studied). Starts the Atlas MCP server over stdio with the project's fake search and fake leave backends through a real MCP client. Lists 3 tools (all `readOnlyHint`), makes good calls, refused calls (blank query, `top_k=500`, `year=1999`, unknown tool `approve_leave`), shows that a `user_id` argument is ignored, and prints the protocol messages in order. |
| `week3-day2-agent.ipynb` | Observe, decide, act. The model returns a typed intent and never names a tool. Runs the logic of `agent/demo.py` with the fake model, prints the trace and the one log line per step (logger `atlas_ai.agent`), a trace record with its model fields, three contract breaks (all `refused`), the step limit (6), the time limit (shortened to 0.05 s to run fast), a tool error, and an instruction hidden in a tool result. |
| `week3-day3-workflow.ipynb` | The four-node leave draft workflow (parse, validate, check balance, propose). A normal proposal, missing dates (one question, then done), a low-balance warning, a refusal before any Core call, Core failing 3 times then resuming with the same key without repeating the model call or a finished Core call, a permanent Core error (no retry), and the read-only Core interface (3 GET routes, no create or approve call). Uses the project's test fixtures `FakeCore` and `form`. |
| `week3-day4-approval-security.ipynb` | Human approval and security. Explains in plain words that the AI only drafts, the employee sends and the manager decides, who may decide what (403 versus 404, self approval, double approval 409) and the audit trail. Runs the project's real Python threat tests with `pytest ai/tests -m threat -q` and reads the counts from pytest's summary line. Shows three threats live with the project's fakes: the MCP server refuses an `approve_leave` call and ignores a `user_id` argument; the AI service route table has no approve or reject route (only `/v1/leave/draft`) and five guessed addresses answer 404; a hostile text is flagged by the upload scan (also when hidden with invisible characters) and the flagged document is not used as a source. |
| `week3-day5-evaluation.ipynb` | Agent quality. Loads the 40 evaluation cases (7 categories, 10 unanswerable = 25 percent, 15 injection), runs `python evals/run_evals.py` from the clone, prints the per-category table and the gate line (`gate=PASS`). Then copies `ai` and `evals` to `/content/atlas_broken`, makes `sanitize` in `atlas_ai/agent/agent.py` do nothing in the copy only, and runs the runner there: `gate=FAIL`, exit code 1, 11 injection cases named as failing. |

## How it was verified (2026-12-03)
Simulated Colab on Windows: a clean Python 3.12 virtual environment (`D:/Temp/claude/colab-sim/venv`) with `mcp==1.30.0`, pydantic, anyio, pytest and Jupyter, and no checkout of this repository. Each notebook was executed on its own, from top to bottom, with `python -m jupyter nbconvert --to notebook --execute <file>`, in an empty drive root so the notebook's own `git clone` into `/content/atlas` ran for real (the public repository was cloned from GitHub each time).

| Notebook | Result | Run time |
|---|---|---|
| `week3-day1-mcp-server.ipynb` | exit 0, no error cell, 3 assertions passed (3 tools, all read-only, none takes a `user_id`; 4 refused calls; `user_id` ignored) | 66 s |
| `week3-day2-agent.ipynb` | exit 0, no error cell, all assertions passed (answered in 2 steps, 3 refusals, `step_limit` at step 6, `time_limit`, `tool_error`, injection dropped) | 25 s |
| `week3-day3-workflow.ipynb` | exit 0, no error cell, all assertions passed (4 nodes in order, `needs_input` then done, `low_balance`, `core_unavailable` then resumed with 1 model call and 4 balance calls, `core_refused` with 1 call, `saved` false) | 24 s |

### Days 4 and 5 (2026-12-03)
Same method, a new clean Python 3.12 virtual environment (`D:/Temp/claude/colab-sim2/venv`), each notebook run on its own in an empty drive root (`subst`), so `/content/atlas` was created by the notebook's own `git clone` and checkout.

| Notebook | Result | Run time |
|---|---|---|
| `week3-day4-approval-security.ipynb` | exit 0, no error cell, all assertions passed (threat tests: 22 passed, 16 skipped, 813 deselected, exit 0; `approve_leave` refused, `user_id` ignored, only caller-token looked up; no approve or reject route, 5 guessed addresses 404; hostile upload `flagged`, not a source) | 83 s |
| `week3-day5-evaluation.ipynb` | exit 0, no error cell, all assertions passed (40 of 40, `gate=PASS`; broken copy: 29 of 40, `gate=FAIL`, exit code 1, injection pass rate 0.267, 11 failing injection cases) | 41 s |

The pytest counts depend on the pinned commit and on which libraries are installed (the Postgres variants skip without `pgserver`); the notebook prints them from pytest's own summary line.

## Not verified
- **Not opened in real Google Colab.** The simulation is a local Jupyter kernel on Windows, not the Colab service (its preinstalled libraries, its Linux shell or its memory limits). The Open in Colab links use the `develop` branch of `shr1-live/fde-tracker-api` and only work once the files are pushed there.
- The Day 1 to Day 5 runs use **fakes only**: no Postgres, no Core API, no real Gemini model. A real model's behaviour is not shown.
- The server in Day 1 is tested over stdio only. Day 4 uses an in-memory connection.
- **Day 4: the .NET approval rules (403, 404, self approval, double approval) and the audit table are explained but not run**: they need the .NET API and Postgres. The Postgres variants of the Python tests are skipped. The web pages were checked in mock mode only. The injection scan is a best effort pattern list.
- **Day 5: every number comes from a scripted fake model.** It proves the guard structure, the runner and the gate, not answer quality. Only one guard (`sanitize`) is broken in the demonstration. A real-model run needs a Gemini key and was not done.
