"""Week 3, Day 1: an MCP server over STDIO that exposes the document assistant's store as two READ-ONLY tools.

Run from vector-lab/:   python -m app.mcp_server

Tools (no write tools exist):
  search_documents  ranked chunks for a query (top_k at most 8), optionally narrowed by department and region
  ask_documents     the assistant's cited answer, or its refusal when the documents do not say

Who is calling is decided by the ENVIRONMENT of this process, never by tool arguments (the process is started by the person or by the
HTTP demo, which sets these from the authenticated caller):
  VECTOR_LAB_MCP_OWNER        tenant (default "local")
  VECTOR_LAB_MCP_DEPARTMENTS  comma separated departments the caller may read (default none)
  VECTOR_LAB_MCP_ADMIN        "1" = may read every department (default "1" only when VECTOR_LAB_MCP_OWNER is not set: single-user local mode)
A tool argument such as user_id, role or department-as-identity is ignored: the department argument is only a NARROWING filter that is ANDed
with the caller's own access rule (assistant.answer_filter), so it can never widen access.

Other settings: VECTOR_LAB_DB_URL / VECTOR_LAB_ALLOW_LOCAL (same as the HTTP service), VECTOR_LAB_MCP_TIMEOUT_S (default 10, per call).
The server refuses to start when VECTOR_LAB_ENV=production. Local, read-only, stdio only: stdout carries protocol messages only.
"""
from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from typing import Annotated, Any, Callable

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .assistant import Assistant, AssistantError, Caller, RequestLog
from .db import database_url
from .engine import VectorLab

SERVER_NAME = "vector-lab"
SERVER_VERSION = "1.0.0"
TOOL_NAMES = ("search_documents", "ask_documents")
MAX_TOP_K = 8
DEFAULT_TIMEOUT_S = 10.0


class ProductionRefused(RuntimeError):
    """The server is a local learning tool and must not start where real data lives."""


def check_environment(env: dict[str, str] | None = None) -> None:
    env = os.environ if env is None else env
    if env.get("VECTOR_LAB_ENV", "").strip().lower() == "production":
        raise ProductionRefused("The MCP server is a local, read-only learning tool and refuses to start with VECTOR_LAB_ENV=production.")


def caller_from_env(env: dict[str, str] | None = None) -> Caller:
    """The identity of this process. Arguments of a tool call never change it."""
    env = os.environ if env is None else env
    owner = env.get("VECTOR_LAB_MCP_OWNER")
    departments = tuple(d.strip().lower() for d in env.get("VECTOR_LAB_MCP_DEPARTMENTS", "").split(",") if d.strip())
    default_admin = "1" if owner is None else "0"
    return Caller(owner or "local", departments, env.get("VECTOR_LAB_MCP_ADMIN", default_admin) == "1")


def timeout_seconds(env: dict[str, str] | None = None) -> float:
    env = os.environ if env is None else env
    try:
        return max(0.001, float(env.get("VECTOR_LAB_MCP_TIMEOUT_S", DEFAULT_TIMEOUT_S)))
    except ValueError:
        return DEFAULT_TIMEOUT_S


# ---------------------------------------------------------------- output shapes (become the tools' JSON Schema outputs)
class Chunk(BaseModel):
    rank: int
    doc_id: str
    title: str
    part: int = Field(description="Part number of the chunk inside its document (1-based)")
    score: float = Field(description="Hybrid (reciprocal rank fusion) score; higher is better")
    text: str


class SearchResult(BaseModel):
    query: str
    count: int
    chunks: list[Chunk]


class Source(BaseModel):
    n: int
    doc_id: str
    title: str
    score: float
    text: str


class AskResult(BaseModel):
    answer: str
    refused: bool = Field(description="True when the documents do not say; the answer is then the standard refusal")
    reason: str | None
    cited: int | None = Field(description="Number n of the source the answer cites as [n]; null when refused")
    sources: list[Source]


# ---------------------------------------------------------------- the work (plain functions: testable without the protocol)
def do_search(asst: Assistant, caller: Caller, query: str, top_k: int, department: str | None, region: str | None) -> dict:
    hits = asst.search(caller, query, top_k, department, region)
    chunks = [{"rank": h.rank, "doc_id": h.doc_id, "title": h.title, "part": int(h.metadata.get("part", 0)), "score": h.score, "text": h.text} for h in hits]
    return {"query": query.strip(), "count": len(chunks), "chunks": chunks}


def do_ask(asst: Assistant, caller: Caller, question: str) -> dict:
    r = asst.ask(caller, question)
    return {"answer": r["answer"], "refused": r["refused"], "reason": r["reason"], "cited": r["cited"],
            "sources": [{"n": s["n"], "doc_id": s["doc_id"], "title": s["title"], "score": s["score"], "text": s["text"]} for s in r["sources"]]}


async def run_limited(fn: Callable[[], Any], seconds: float) -> Any:
    """Run blocking work off the event loop with a hard time limit. Failures become a ToolError (an MCP error result) with a plain message:
    no stack trace and no internal detail is returned."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn), timeout=seconds)
    except asyncio.TimeoutError:
        raise ToolError(f"timeout: the call took longer than {seconds:g} s and was stopped.") from None
    except AssistantError as e:
        raise ToolError(f"{e.code}: {e.message}") from None
    except Exception as e:  # never leak internals; the detail goes to stderr (the client does not see stderr as a protocol message)
        print(f"vector-lab mcp: {type(e).__name__} during a tool call", file=sys.stderr)
        raise ToolError("internal_error: the call failed. Nothing was changed (all tools are read-only).") from None


# ---------------------------------------------------------------- the server
class _State:
    assistant: Assistant | None = None
    caller: Caller | None = None


state = _State()


def _open_store() -> Assistant:
    lab = VectorLab(database_url(allow_local=os.environ.get("VECTOR_LAB_ALLOW_LOCAL") == "1"))
    lab.emb.embed_query("warm up")  # load the embedding model now, so the per-call time limit only covers the call itself
    return Assistant(lab, RequestLog(None))  # no request log from this process: nothing is written anywhere


@asynccontextmanager
async def lifespan(_: FastMCP):
    if state.assistant is None:
        state.assistant = await asyncio.to_thread(_open_store)
    state.caller = caller_from_env()
    try:
        yield
    finally:
        state.assistant.lab.close()
        state.assistant = None


mcp = FastMCP(SERVER_NAME, instructions="Read-only search and cited question answering over the vector-lab document store.", lifespan=lifespan)
mcp._mcp_server.version = SERVER_VERSION  # reported in serverInfo during initialize
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


@mcp.tool(annotations=_READ_ONLY)
async def search_documents(
    query: Annotated[str, Field(min_length=2, max_length=500, description="What to look for")],
    top_k: Annotated[int, Field(ge=1, le=MAX_TOP_K, description="How many chunks to return (1 to 8)")] = 3,
    department: Annotated[str | None, Field(pattern=r"^[a-z0-9_-]{2,30}$", description="Only chunks of this department (narrows; never widens access)")] = None,
    region: Annotated[str | None, Field(min_length=1, max_length=30, description="Only chunks for this region, for example EU")] = None,
) -> SearchResult:
    """Search the document store and return ranked chunks (document id, title, part number, score, text). Read-only."""
    asst, caller = state.assistant, state.caller
    return SearchResult(**await run_limited(lambda: do_search(asst, caller, query, top_k, department, region), timeout_seconds()))


@mcp.tool(annotations=_READ_ONLY)
async def ask_documents(question: Annotated[str, Field(min_length=2, max_length=500, description="A question the documents may answer")]) -> AskResult:
    """Ask a question. Returns the assistant's cited answer, or its refusal when the documents do not say. Read-only."""
    asst, caller = state.assistant, state.caller
    return AskResult(**await run_limited(lambda: do_ask(asst, caller, question), timeout_seconds()))


def main() -> int:
    try:
        check_environment()
    except ProductionRefused as e:
        print(str(e), file=sys.stderr)
        return 2
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
