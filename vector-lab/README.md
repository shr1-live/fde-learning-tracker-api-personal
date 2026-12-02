# Vector lab (Week 2, Day 3: vector search), Postgres + pgvector

Vector retrieval with metadata filters, built from LangChain parts. **This branch uses Postgres with pgvector (the primary store; Supabase works).**
The Chroma version (offline, no database server) is on the branch `feature/week2-day3-vector-chroma-local`. Switch with `git switch <branch>`.

| Part | What | Where |
|---|---|---|
| Vector database | **Postgres + pgvector**: HNSW index (cosine), generated full-text column, JSONB metadata, row security on | `app/engine.py`, `sql/001_vector_chunks_384.sql` |
| Embeddings | `BAAI/bge-small-en-v1.5` (384 numbers, quantized ONNX through fastembed, CPU, no key); model name stored on every row | `BgeEmbeddings` |
| Chunking | LangChain `RecursiveCharacterTextSplitter` (400 characters, overlap 60), stable chunk ids | `VectorLab.ingest` |
| Search | semantic (vector), keyword (Postgres full-text), hybrid (reciprocal rank fusion); Top-K; metadata filter as bound SQL parameters | `VectorLab.search`, `filter_sql` |
| Pipeline | LangGraph: plan (filter from the question) -> route by mode -> search -> evidence gate | `app/graph.py` |
| HTTP API | FastAPI: `/search`, `/documents`, `/stats` | `app/server.py` |
| Evaluation | 25 fixed questions, mode x K, filter effect, threshold, latency, index scale | `run_eval.py` |
| Tests | 48 tests on the real model and a real Postgres | `tests/` |

## Set up with Supabase

1. Dashboard > Database > Extensions: switch on **vector**.
2. Dashboard > Connect: copy the **Session pooler** (or Direct) connection string. Do not use the Transaction pooler (port 6543).
3. `copy .env.example .env` and put the string in `VECTOR_LAB_DB_URL`. The `.env` file is git-ignored; never commit or paste it.
4. Use a test project: the tests create and delete rows (they only touch tables named `vector_chunks_*`, `scale_t` and the owners `t-*`, `eval`, `scale`).

## Run

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m pytest tests            # 48 tests; first run downloads the 70 MB model
.venv\Scripts\python run_eval.py --scale        # writes results/eval_pgvector.json and .csv (scale test needs about 4 minutes)
$env:VECTOR_LAB_ALLOW_LOCAL = "1"               # only if you have no VECTOR_LAB_DB_URL: use the local embedded Postgres
.venv\Scripts\uvicorn app.server:app --port 8100
```

Without `VECTOR_LAB_DB_URL`, tests and evaluation start a local Postgres 16 with pgvector through the `pgserver` package (data in `data/pg`, no Docker).

```
curl -X POST localhost:8100/documents/sample
curl -X POST localhost:8100/search -H "content-type: application/json" \
  -d '{"question":"How many days of annual leave do I get?","mode":"hybrid","k":3,"filter":{"region":"Germany"}}'
```

Filters: `{"region": "UK"}`, `{"year": {"$gte": 2025}}`, `{"$and": [...]}`, `{"$or": [...]}`, `{"department": {"$in": ["hr","it"]}}`, `$ne`, `$gt`, `$lt`, `$lte`.
Set `VECTOR_LAB_KEY` to require an `X-Api-Key` header.

## MCP server (Week 3, Day 1)

### Demo runbook (live demo on this laptop)

Proven on Windows 11 with the real service, the real page and Chrome (numbers below are measured, see `docs/evidence/week3-day1-mcp.md`).

1. **Start the service** (terminal 1, from `vector-lab/`; PowerShell). `VECTOR_LAB_CORS` must contain the origin the portal runs on, because the browser calls the service directly (the built-in list has 5173 and 4173, not 5188):
   ```
   cd vector-lab
   $env:VECTOR_LAB_ALLOW_LOCAL = "1"                    # local embedded Postgres (data/pg), or set VECTOR_LAB_DB_URL instead
   $env:VECTOR_LAB_CORS = "http://localhost:5188"       # the portal's address; never "*"
   .venv\Scripts\uvicorn app.server:app --port 8100
   ```
2. **Load the sample documents into the assistant store** (terminal 2, once; it is kept in the database). The MCP tools read the assistant store (owner `local`), NOT the store of the Vector search tab, so `POST /documents/sample` is the wrong call here (the search returns 0 chunks):
   ```
   curl -X POST localhost:8100/assistant/sample
   ```
3. **Start the portal** (terminal 3, in the web repo): `npm run dev -- --port 5188 --strictPort`, open `http://localhost:5188/lab?tab=mcp` and sign in with the dev email.
4. **Warm up before the audience arrives**: click **Discover tools** once. The first call starts the MCP server (imports and the embedding model): about 8 to 10 s here, up to about a minute on a cold machine or the first run (the page says so after 3 s). The service then keeps that one server process, so every later call takes about 0.3 to 1.5 s. The process is replaced if it dies and closed when the service stops.
5. **Two minute click path** (the page, tab MCP):
   1. **Discover tools**: "Connected", two tools, read only, schemas (open "Input schema").
   2. Tool `search_documents`, query "Can I work from home?", Top K 4, **Call the tool**: ranked chunks, and under "What happened" the real protocol events (initialize, tools/list, tools/call). On a reused session the three initialize lines are marked `session reused`.
   3. Tool `ask_documents`, question "How many days of paid annual leave do I get?": a cited answer with its sources.
   4. Same tool, question "What is the CEO salary?": the standard refusal ("not enough evidence"), not a guess.
   5. **Try an unsafe call** (`top_k: 500`, `role: "admin"`): the server refuses the range error; the `role` argument is ignored, identity comes only from the server's environment.
   6. Say: this is the same server a host can start itself. Now connect Claude Code or Claude Desktop (below) and ask the same question, "How many days of paid annual leave do I get?": the host lists the same two tools and calls them.
6. **Connect the host** (needs your own Python path and DB URL; `claude mcp list` should then show `vector-lab` as connected): the Claude Code and Claude Desktop settings are in the next section. The host starts its own server process; it does not share the one the service keeps.
7. **If something fails**: "Cannot reach the vector service" = service not running, wrong port or the origin is missing from `VECTOR_LAB_CORS`. "0 chunks" = step 2 was skipped. Slow first call = step 4, not an error. After the demo: stop uvicorn (Ctrl+C closes the MCP process too) and the portal.

Settings: `VECTOR_LAB_MCP_REUSE=0` turns the session reuse off (every call starts its own process, 8 to 10 s each); `VECTOR_LAB_MCP_HTTP_TIMEOUT_S` (default 90) is the overall limit of one call.

An MCP server over STDIO that exposes the document store through two **read-only** tools. Code: `app/mcp_server.py` (server), `app/mcp_demo.py`
(the HTTP demo that runs it as a child process), tests: `tests/test_mcp_server.py`. Local only, stdio only, not deployed.

Run it from `vector-lab/` (it waits for a client on stdin; it is not meant to be typed into):

```
cd vector-lab
python -m app.mcp_server
```

| Tool | Input | Output |
|---|---|---|
| `search_documents` | `query` (2 to 500 characters), `top_k` (1 to 8, default 3), optional `department`, optional `region` | `{query, count, chunks:[{rank, doc_id, title, part, score, text}]}` |
| `ask_documents` | `question` (2 to 500 characters) | `{answer, refused, reason, cited, sources:[{n, doc_id, title, score, text}]}`: a cited answer, or the standard refusal when the documents do not say |

Both tools are marked `readOnlyHint`, have JSON Schema for input and output, stop after 10 seconds (`VECTOR_LAB_MCP_TIMEOUT_S`), and return failures as MCP
errors (`isError`) with a plain message, never a stack trace. There are no write tools. The server refuses to start with `VECTOR_LAB_ENV=production`.

**Who is calling** is set by the environment of the server process, never by arguments (a `user_id`, `role` or `owner` argument is ignored):
`VECTOR_LAB_MCP_OWNER` (default `local`), `VECTOR_LAB_MCP_DEPARTMENTS` (comma separated), `VECTOR_LAB_MCP_ADMIN=1`. With none of them set it runs in single-user
local mode (owner `local`, may read every department), like the HTTP service. The `department` and `region` arguments are only narrowing filters ANDed with the
caller's own access rule (the same rule as the assistant), so they cannot widen access. The database is `VECTOR_LAB_DB_URL` (or `VECTOR_LAB_ALLOW_LOCAL=1`).

Connect **Claude Code** (run from `vector-lab/` so `app` is importable; replace the Python path and the connection string with your own, never paste a real password into a shared file):

```
cd vector-lab
claude mcp add vector-lab --env VECTOR_LAB_DB_URL=<your postgres url> --env VECTOR_LAB_MCP_OWNER=<your owner> --env VECTOR_LAB_MCP_DEPARTMENTS=hr,it -- <path-to-python> -m app.mcp_server
claude mcp list
```

Claude Code starts the server in the directory where you ran the command. If you add it from another folder, use `claude mcp add-json` with a `cwd` field, or the JSON below.

Connect **Claude Desktop** (`claude_desktop_config.json`; placeholders in angle brackets):

```json
{
  "mcpServers": {
    "vector-lab": {
      "command": "<path-to-python>",
      "args": ["-m", "app.mcp_server"],
      "cwd": "<path-to>/vector-lab",
      "env": {
        "VECTOR_LAB_DB_URL": "<your postgres url>",
        "VECTOR_LAB_MCP_OWNER": "<your owner>",
        "VECTOR_LAB_MCP_DEPARTMENTS": "hr,it"
      }
    }
  }
}
```

If your Claude Desktop version ignores `cwd`, use `"command": "<path-to-python>"` with `"args": ["-c", "import os; os.chdir(r'<path-to>/vector-lab'); import runpy; runpy.run_module('app.mcp_server', run_name='__main__')"]`.

**HTTP demo endpoints** (same `X-Api-Key` / `VECTOR_LAB_USERS` check as the assistant routes, plus a rate limit of 12 calls a minute per caller, `VECTOR_LAB_MCP_RATE`).
The service runs the real server as ONE long-lived child process (it inherits only the database URL and the caller's identity, not the service's keys), kept under a lock, restarted if it dies or when another identity calls, and closed when the service stops. Each call runs `tools/list` and `tools/call` with the official MCP client and returns the messages it saw as `events`; `initialize` happens when the child starts, and later calls show those handshake messages again marked `session reused`. Starting the child loads the embedding model: about 8 to 10 s here, up to about 50 s on a cold machine; calls on the running child take about 0.3 to 1.5 s
(the overall limit is `VECTOR_LAB_MCP_HTTP_TIMEOUT_S`, default 90).

```
curl localhost:8100/mcp/info -H "X-Api-Key: <key>"
curl -X POST localhost:8100/mcp/call -H "X-Api-Key: <key>" -H "content-type: application/json"   -d '{"tool":"search_documents","arguments":{"query":"laptop lock","top_k":3}}'
```

## Agent (Week 3, Day 2)

A small single agent in `app/agent.py`: observe, decide, act, repeat. Tools: the same two read-only functions as the MCP server (`search_documents`, `ask_documents`), run as the authenticated caller. Default decider: a deterministic script (no model, no key). Optional: `VECTOR_LAB_AGENT_DECIDER=ollama` (local model; not run in the proof, see `docs/evidence/week3-day2-agent.md`).

- `GET /agent/info` the allowed tools, the limits, the stop reasons.
- `POST /agent/run` body `{"question": "...", "max_steps": 1..6 (optional, can only lower the limit)}`; returns `{stop_reason, answer, steps, decider, limits, duration_ms}`. Stop reason is one of `answered`, `refused`, `step_limit`, `time_limit`, `tool_error`.
- Limits (environment): `VECTOR_LAB_AGENT_MAX_STEPS` (default 6, 1 to 10), `VECTOR_LAB_AGENT_TIME_S` (default 30, 0.05 to 120), `VECTOR_LAB_AGENT_RATE` (runs per minute per caller, default 12). Disabled when `VECTOR_LAB_ENV=production`.
- Same demo set-up as the MCP section (load documents with `POST /assistant/sample`), then `http://localhost:5188/lab?tab=agent`.

```
curl -X POST localhost:8100/agent/run -H "content-type: application/json" -d '{"question":"After how many minutes does a company laptop lock itself?"}'
```

## Limits

- Documents are invented; results show how the methods compare here, not on real company documents.
- Keyword search is Postgres full-text ranking (`ts_rank_cd`), not BM25: it has no inverse-document-frequency weight, so its scores differ from the Chroma branch.
- Every query is scoped to one `owner`; real per-person policies and sign-in are Day 5.
- Not yet tested against a hosted Supabase project (only a local Postgres 16 with pgvector 0.6.2). Supabase has a newer pgvector (iterative index scans for filtered searches).
