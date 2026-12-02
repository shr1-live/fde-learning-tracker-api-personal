# Week 3, Day 1 evidence: MCP fundamentals, a read-only MCP server over the vector lab

**Task:** build an MCP server (official Python SDK, stdio) that exposes the Day 5 document store through two read-only tools, show a real client talking to it, and show the real protocol messages in the Practice lab.

Code: `vector-lab/app/mcp_server.py` (server), `vector-lab/app/mcp_demo.py` (HTTP demo: runs the server as a child process with the official MCP client and records every message), `vector-lab/app/server.py` (`GET /mcp/info`, `POST /mcp/call`), `vector-lab/app/assistant.py` (new read-only `Assistant.search`), `vector-lab/tests/test_mcp_server.py` (22 tests). How to run and connect Claude Code or Claude Desktop: `vector-lab/README.md`, section "MCP server".

Built on the Day 5 assistant (same store, same access rules). Tested on a local Postgres 16 with pgvector (pgserver) and the real embedding model, with `mcp==1.30.0`. **Not tested on Supabase. Not deployed. Local only.**

## What it does
| Part | Behaviour |
|---|---|
| Transport | stdio only: `cd vector-lab` then `python -m app.mcp_server`; stdout carries protocol messages only |
| `search_documents` | `query`, `top_k` (1 to 8, default 3), optional `department`, `region`; returns ranked chunks with doc id, title, part number, score, text |
| `ask_documents` | `question`; returns the assistant's cited answer or its standard refusal (reuses `Assistant.ask`: nothing is duplicated) |
| Schemas | JSON Schema for inputs and for outputs; both tools carry `readOnlyHint: true` (and `destructiveHint: false`) |
| Limits | 10 s per call (`VECTOR_LAB_MCP_TIMEOUT_S`); failures come back as MCP errors (`isError`) with a plain message, no stack trace |
| Identity | from the process environment (`VECTOR_LAB_MCP_OWNER`, `_DEPARTMENTS`, `_ADMIN`), never from arguments; `user_id`, `role`, `owner` and similar arguments are ignored; `department` and `region` only narrow (ANDed with the assistant's access rule) |
| Production | refuses to start with `VECTOR_LAB_ENV=production` (exit code 2) |
| Write tools | none exist |
| `GET /mcp/info` | the real `initialize` + `tools/list` against a child process: `{name, version, transport:"stdio", read_only, tools:[{name, description, input_schema, read_only}]}` |
| `POST /mcp/call` | body `{tool, arguments}`; real `initialize`, `tools/list`, `tools/call`; returns `{ok, tool, events:[{t_ms, direction, method, summary}], request, result | error, duration_ms}` |

## Security rules for the HTTP demo
| Rule | Test |
|---|---|
| Same key check as the other assistant routes (`VECTOR_LAB_USERS` or `VECTOR_LAB_KEY`): 401 without a key | H01, H02 |
| Bad body is 400 (not JSON, not an object, unknown tool, arguments not an object, arguments over 4000 bytes, extra fields), body over 8000 bytes is 413; input is never echoed | H03 |
| The child runs as the authenticated caller; arguments cannot change that | H07, M08 |
| The child gets only the database URL and the caller's identity (not `VECTOR_LAB_KEY`, `VECTOR_LAB_USERS` or other variables); secret-looking argument names are masked as `***` | H08 |
| Rate limit (12 per minute per caller, `VECTOR_LAB_MCP_RATE`), 429; disabled with 403 when `VECTOR_LAB_ENV=production` | H09 |
| Hard time limit for start, handshake and call (`VECTOR_LAB_MCP_HTTP_TIMEOUT_S`, default 90 s); the child is stopped; reported as 504 | H10 |

The existing routes have no rate limit; only the MCP routes got one (each call starts a process).

## Results
- **New tests: 22 pass** (`tests/test_mcp_server.py`): M01 to M12 (the server over a real stdio session), H01 to H10 (HTTP).
- **Existing vector-lab tests: 82 pass** (`--ignore=tests/test_mcp_server.py`). **Whole `vector-lab/tests` folder run together: 104 passed (82 + 22), 0 failed**, 160 s.
- **Tests can fail:** I changed the server so the search used an admin identity instead of the caller's; M08 and H07 failed; the code was restored. A first version of M08 did NOT fail on that mistake (an empty result passed the subset check), so I added a check that the result is not empty.
- **A real finding:** the assistant answered a UK leave question for an IT-only caller from an IT document (remote work addendum). That is the extractive answer working as designed (every source shown was one the caller may read), not a leak, but the answer is off-topic. My first test assumed a refusal; I changed it to check the sources instead.
- **Slow start:** each call starts a process that imports the SDK and the embedding model and opens the database: 6 to 9 s warm, up to about 50 s on this machine when cold. The 10 s limit covers the call only (the model is loaded before the server accepts calls).

## What is not done
- Not deployed. Local only; not tested on Supabase. (The page was later run against this service: see "Real integration" below.)
- stdio only: no HTTP/SSE transport, so no remote MCP server.
- No authentication beyond the API key of the HTTP service. The stdio server trusts the environment of the process that starts it; there is no per-call sign-in.
- Resources and prompts are not built (studied only): only tools exist.
- Claude Desktop was not tried. Claude Code 2.1.332: `claude mcp add` and `claude mcp list` were run (see below); a real conversation with the tools was not.
- The 10 s limit stops waiting for a call; the worker thread of a slow query is not killed.
- The HTTP demo keeps ONE child process (see below), not a pool: calls from the same identity take turns, another identity restarts the child.
- Rate limiting is in memory, per process.

## Real integration (service + real page + Chrome), session reuse
Run on Windows 11: uvicorn on port 8100, local pgserver Postgres, sample documents loaded with `POST /assistant/sample` (the MCP tools read the assistant store; `/documents/sample` is the Vector search tab's store and leaves MCP search at 0 chunks), the web page on port 5188 with `VECTOR_LAB_CORS=http://localhost:5188`. Page evidence: `docs/evidence/week3-day1-mcp-web/README.md` in the web repo (section "Real backend").

- **Result shapes matched the page** with no change: search `{query, count, chunks:[{rank, doc_id, title, part, score, text}]}`, ask `{answer, refused, reason, cited, sources:[{n, doc_id, title, score, text}]}` (a refusal still lists `sources`), unsafe call `HTTP 200, ok:false, error.code "tool_error"` (top_k over 8; the `role` argument is ignored).
- **Latency before the change:** every call started its own process: 8.7, 8.3, 9.2 s for the same search (warm machine), 7.8 to 9.1 s for search, cited answer, refusal and unsafe call. That is over the 8 s line, so session reuse was built.
- **Session reuse (`app/mcp_demo.py`):** one long-lived MCP stdio child per service process, in its own event loop thread, guarded by a lock (calls take turns; a waiting call gets 429 `busy` after the time limit), keyed by identity (owner, departments, admin, database): another identity, a dead child or a timeout closes it and starts a new one; the service shutdown hook and `atexit` close it; `VECTOR_LAB_MCP_REUSE=0` turns it off. Safety rules unchanged: identity from the environment only, narrowing filters only, rate limit, secret masking, the hard time limit (a timeout kills the child).
- **Latency after:** first call (cold start) 10.4 s with curl (7.9 s in the browser run); later calls 0.40 to 0.44 s with curl (search); in the browser 0.1 to 2 s click-to-result.
- **Events stay real:** each call returns the real `tools/list` and `tools/call` messages of that call. The `initialize` exchange happened at child start, so a reused call shows it again with the summary prefixed `session reused: ... (handshake done N s ago)` and `t_ms` 0. They are labelled copies of real messages, not new ones.
- **New tests: 7** (R01 to R07): the second call uses the same child process (same pid) and labels the old handshake; a killed child is replaced on the next call (new pid, real new handshake); `shutdown_session` closes the child and is safe to repeat; the service shutdown hook closes the child; another identity gets its own child and an IT-only caller still sees only IT documents; a timeout closes the child and the next call starts a new one; reuse can be switched off. H10 now starts cold. `tests/test_mcp_server.py`: 29 passed (22 + 7). Whole `vector-lab/tests` folder: 111 passed (82 + 29), 0 failed, 158 s.
- **Claude Code CLI (2.1.332), isolated:** with `CLAUDE_CONFIG_DIR=D:/Temp/claude/cc-demo` (a throwaway folder; the real config file was not touched), from `vector-lab/`: `claude mcp add vector-lab --env VECTOR_LAB_ALLOW_LOCAL=1 --env VECTOR_LAB_MCP_OWNER=local -- <venv python> -m app.mcp_server`, then `claude mcp list` printed `vector-lab: ... - Connected` (8.5 s). Then `claude mcp remove`. Not tried: a conversation in Claude Code or Claude Desktop that calls the tools (needs a signed-in session).
- **Still not proven:** graceful shutdown by Ctrl+C of a real uvicorn on Windows (proven with the test client's shutdown hook and by killing the child; a force-killed service leaves its pgserver Postgres running); two different people using the service at the same time (they take turns and restart the child); a child that hangs inside the database call; idle timeout (the child stays up, holding the embedding model in memory, until the service stops).
