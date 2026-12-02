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
- Not deployed. Local only; not tested on Supabase or in a browser. The portal page that shows the events is a separate change in the web repo and was not run here.
- stdio only: no HTTP/SSE transport, so no remote MCP server.
- No authentication beyond the API key of the HTTP service. The stdio server trusts the environment of the process that starts it; there is no per-call sign-in.
- Resources and prompts are not built (studied only): only tools exist.
- Not tried with Claude Code or Claude Desktop in this session: the connection commands in the README were written from the documented syntax and are untested here. The server was exercised with the official Python MCP client only.
- The 10 s limit stops waiting for a call; the worker thread of a slow query is not killed.
- The HTTP demo starts a new process per call (by design, to show the real handshake); there is no process pool.
- Rate limiting is in memory, per process.
