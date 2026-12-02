"""Week 3, Day 1: the HTTP side of the MCP demo. Both endpoints spawn the REAL MCP stdio server (`python -m app.mcp_server`) as a child
process and talk to it with the official MCP client: initialize, list_tools and (for /mcp/call) call_tool. Every JSON-RPC message that
crosses the pipe is recorded as an event, so the portal's "real log" is what really happened, not a script.

Safety:
  * the tool must be one of the two known tools; arguments must be an object of at most MAX_ARGS_BYTES; bad input is a 400
  * the child inherits only a small environment (see child_env): never VECTOR_LAB_KEY, VECTOR_LAB_USERS or other settings of the service
  * the child acts as the authenticated caller (owner, departments, admin) and nothing in `arguments` can change that
  * a hard time limit covers start, handshake and call; the child is killed when it ends
  * values of keys that look like secrets are replaced by *** in the echoed request and the event summaries
  * calls are rate limited per caller and at most MAX_PARALLEL run at once (starting a process costs real memory)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
from datetime import timedelta
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .assistant import AssistantError, Caller
from .db import ROOT, database_url
from .mcp_server import TOOL_NAMES

MAX_ARGS_BYTES = 4000
MAX_BODY_BYTES = 8000
MAX_PARALLEL = 2
TOTAL_TIMEOUT_S = float(os.environ.get("VECTOR_LAB_MCP_HTTP_TIMEOUT_S", "90"))
_SECRET_KEY = re.compile(r"key|token|secret|password|passwd|authorization|credential", re.I)
_PARALLEL = threading.BoundedSemaphore(MAX_PARALLEL)


# ---------------------------------------------------------------- rate limit
class RateLimiter:
    """A sliding window per caller, in memory (one process). The service has no shared rate limit for its other routes; this one exists
    because each call starts a process."""

    def __init__(self, limit: int, window_s: float = 60.0):
        self.limit, self.window, self._hits, self._lock = limit, window_s, {}, threading.Lock()

    def check(self, who: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(who, []) if now - t < self.window]
            if len(hits) >= self.limit:
                self._hits[who] = hits
                raise AssistantError(429, "rate_limited", f"At most {self.limit} MCP calls per minute. Try again in a moment.")
            hits.append(now)
            self._hits[who] = hits


def _limit() -> int:
    try:
        return max(1, int(os.environ.get("VECTOR_LAB_MCP_RATE", "12")))
    except ValueError:
        return 12


_limiter: RateLimiter | None = None


def rate_limit(caller: Caller) -> None:
    global _limiter
    if _limiter is None or _limiter.limit != _limit():
        _limiter = RateLimiter(_limit())
    _limiter.check(caller.owner)


# ---------------------------------------------------------------- input
def parse_call_body(raw: bytes) -> tuple[str, dict]:
    """Validate the body of POST /mcp/call. Raises AssistantError(400/413) with a plain message; never echoes the input."""
    if len(raw) > MAX_BODY_BYTES:
        raise AssistantError(413, "too_large", f"The request body is larger than {MAX_BODY_BYTES} bytes.")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise AssistantError(400, "bad_json", "The body must be JSON.")
    if not isinstance(body, dict) or set(body) - {"tool", "arguments"}:
        raise AssistantError(400, "bad_body", 'The body must be an object with "tool" and "arguments" only.')
    tool, args = body.get("tool"), body.get("arguments", {})
    if not isinstance(tool, str) or tool not in TOOL_NAMES:
        raise AssistantError(400, "unknown_tool", f"tool must be one of {list(TOOL_NAMES)}.")
    if not isinstance(args, dict):
        raise AssistantError(400, "bad_arguments", "arguments must be an object.")
    if len(json.dumps(args).encode()) > MAX_ARGS_BYTES:
        raise AssistantError(400, "arguments_too_large", f"arguments are larger than {MAX_ARGS_BYTES} bytes.")
    return tool, args


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if _SECRET_KEY.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


# ---------------------------------------------------------------- the child process
def child_env(caller: Caller, db_url: str) -> dict[str, str]:
    """The only variables added to the child's basic OS environment (PATH, temp dirs, ...; the MCP client supplies those)."""
    env = {"VECTOR_LAB_DB_URL": db_url, "VECTOR_LAB_MCP_OWNER": caller.owner, "VECTOR_LAB_MCP_DEPARTMENTS": ",".join(caller.departments),
           "VECTOR_LAB_MCP_ADMIN": "1" if caller.admin else "0", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    for name in ("VECTOR_LAB_MCP_TIMEOUT_S", "FASTEMBED_CACHE_PATH", "HF_HOME"):  # optional, only when the service has them
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def server_params(caller: Caller, db_url: str) -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], env=child_env(caller, db_url), cwd=str(ROOT))


class _Recorder:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.events: list[dict] = []
        self.methods: dict[Any, str] = {}  # request id -> method, to label the answers

    def add(self, direction: str, message: Any) -> None:
        root = message.root if hasattr(message, "root") else message
        data = root.model_dump(mode="json", exclude_none=True)
        method, rid = data.get("method"), data.get("id")
        if method and rid is not None:
            self.methods[rid] = method
        if not method:
            method = self.methods.get(rid, "response")
        self.events.append({"t_ms": round((time.perf_counter() - self.t0) * 1000, 1), "direction": direction, "method": method,
                            "summary": _summary(method, data, is_response=("method" not in data))})


def _short(value: Any, n: int = 60) -> str:
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return s if len(s) <= n else s[: n - 1] + "..."


def _summary(method: str, data: dict, is_response: bool) -> str:
    if "error" in data:
        e = data["error"]
        return _short(f"error {e.get('code')}: {e.get('message')}", 160)
    if not is_response:
        p = data.get("params") or {}
        if method == "initialize":
            return f"protocol {p.get('protocolVersion')}, client {(p.get('clientInfo') or {}).get('name')}"
        if method == "tools/call":
            args = ", ".join(f"{k}={_short(v, 40)}" for k, v in redact(p.get("arguments") or {}).items())
            return f"{p.get('name')}({args})"
        return method
    r = data.get("result") or {}
    if method == "initialize":
        info = r.get("serverInfo") or {}
        return f"server {info.get('name')} {info.get('version')}, protocol {r.get('protocolVersion')}"
    if method == "tools/list":
        return f"{len(r.get('tools', []))} tools: " + ", ".join(t["name"] for t in r.get("tools", []))
    if method == "tools/call":
        s = r.get("structuredContent")
        if r.get("isError"):
            return _short("tool error: " + "".join(c.get("text", "") for c in r.get("content", [])), 160)
        if isinstance(s, dict) and "chunks" in s:
            return f"{s.get('count')} chunks"
        if isinstance(s, dict) and "refused" in s:
            return "refused" if s["refused"] else f"answered, cites {s.get('cited')}"
        return "ok"
    return "ok"


class _Spy:
    """Wraps one end of the stdio streams and records every message that passes through."""

    def __init__(self, inner, rec: _Recorder, direction: str):
        self._inner, self._rec, self._dir = inner, rec, direction

    async def send(self, item) -> None:
        self._rec.add(self._dir, item.message)
        await self._inner.send(item)

    async def __aiter__(self):
        async for item in self._inner:
            if not isinstance(item, Exception):
                self._rec.add(self._dir, item.message)
            yield item

    async def __aenter__(self):
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self._inner.__aexit__(*exc)

    async def aclose(self) -> None:
        await self._inner.aclose()


async def _talk(params: StdioServerParameters, tool: str | None, arguments: dict | None, rec: _Recorder, out: dict) -> None:
    with open(os.devnull, "w") as errlog:  # the child's stderr is not part of the protocol and is not shown
        async with stdio_client(params, errlog=errlog) as (read, write):
            async with ClientSession(_Spy(read, rec, "server->client"), _Spy(write, rec, "client->server")) as session:
                init = await session.initialize()
                out["server_name"], out["server_version"] = init.serverInfo.name, init.serverInfo.version
                tools = await session.list_tools()
                out["tools"] = [{"name": t.name, "description": t.description or "", "input_schema": t.inputSchema,
                                 "read_only": bool(t.annotations and t.annotations.readOnlyHint)} for t in tools.tools]
                if tool:
                    res = await session.call_tool(tool, arguments or {}, read_timeout_seconds=timedelta(seconds=TOTAL_TIMEOUT_S))
                    out["is_error"] = bool(res.isError)
                    out["structured"] = res.structuredContent
                    out["text"] = "".join(getattr(c, "text", "") for c in res.content)


def _run_loop(coro):
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()  # subprocesses need Proactor on Windows
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _session(caller: Caller, tool: str | None, arguments: dict | None) -> tuple[dict, _Recorder, str | None]:
    """Returns (data, recorder, failure). failure is None, "timeout" or "unavailable"."""
    if os.environ.get("VECTOR_LAB_ENV", "").strip().lower() == "production":
        raise AssistantError(403, "disabled", "The MCP demo is disabled when VECTOR_LAB_ENV=production.")
    if not _PARALLEL.acquire(blocking=False):
        raise AssistantError(429, "busy", "Too many MCP calls are running. Try again in a moment.")
    rec, out, failure = _Recorder(), {}, None
    try:
        db_url = database_url(allow_local=os.environ.get("VECTOR_LAB_ALLOW_LOCAL") == "1")
        params = server_params(caller, db_url)
        try:
            _run_loop(asyncio.wait_for(_talk(params, tool, arguments, rec, out), TOTAL_TIMEOUT_S))
        except asyncio.TimeoutError:
            failure = "timeout"
        except BaseException as e:  # a crashed child, a closed pipe, a protocol error: report plainly, never the traceback
            print(f"vector-lab mcp demo: {type(e).__name__}", file=sys.stderr)
            failure = "unavailable"
    finally:
        _PARALLEL.release()
    return out, rec, failure


# ---------------------------------------------------------------- the two endpoints' logic
def info(caller: Caller) -> dict:
    out, _, failure = _session(caller, None, None)
    if failure or "tools" not in out:
        raise AssistantError(504 if failure == "timeout" else 502, failure or "unavailable", "The MCP server did not answer.")
    return {"name": out["server_name"], "version": out["server_version"], "transport": "stdio", "read_only": all(t["read_only"] for t in out["tools"]),
            "tools": out["tools"]}


def call(caller: Caller, tool: str, arguments: dict) -> tuple[int, dict]:
    started = time.perf_counter()
    out, rec, failure = _session(caller, tool, arguments)
    body: dict = {"ok": False, "tool": tool, "events": rec.events, "request": {"tool": tool, "arguments": redact(arguments)}}
    status = 200
    if failure:
        status = 504 if failure == "timeout" else 502
        body["error"] = {"code": failure, "message": "The MCP call took too long and was stopped." if failure == "timeout" else "The MCP server did not answer."}
    elif out.get("is_error"):
        text = "\n".join(l for l in out.get("text", "").splitlines() if not l.strip().startswith("For further information"))  # drop the pydantic docs link
        body["error"] = {"code": "tool_error", "message": _short(text, 400)}
    else:
        body["ok"] = True
        body["result"] = out.get("structured") if out.get("structured") is not None else {"text": out.get("text", "")}
    body["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return status, body
