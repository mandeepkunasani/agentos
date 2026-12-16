"""Permission-controlled tool registry.

A tool runs only if (1) it is enabled for the workspace, (2) it is in the agent's tool list, and
(3) its per-agent configuration allows the requested resource (e.g. which datasets sql_query may
read). There is no shell tool and no file-system access outside workspace documents.
"""
import ast
import io
import json
import operator
import re
import sqlite3
import time
from dataclasses import dataclass

import httpx
import jsonschema
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Agent, Document, Workspace
from ..services import knowledge
from .sandbox import SandboxViolation, run_python

settings = get_settings()


@dataclass
class ToolContext:
    db: Session
    workspace_id: int
    agent: Agent
    execution_id: str | None = None
    workflow_id: int | None = None


class ToolDenied(Exception):
    pass


def _table_name(filename: str) -> str:
    s = re.sub(r"[^a-z0-9_]", "_", filename.lower().rsplit(".", 1)[0]).strip("_") or "data"
    return ("t_" + s) if s[0].isdigit() else s


def permitted_datasets(ctx: ToolContext) -> list[Document]:
    allowed = (ctx.agent.tool_config or {}).get("sql_query", {}).get("datasets") or (ctx.agent.tool_config or {}).get("csv_analysis", {}).get("datasets")
    q = select(Document).where(Document.workspace_id == ctx.workspace_id, Document.is_dataset.is_(True))
    if allowed:
        q = q.where(Document.id.in_(allowed))
    return list(db_docs for db_docs in ctx.db.scalars(q))


# ---------------- implementations ----------------
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"sqrt": lambda x: x ** 0.5, "abs": abs, "round": round, "min": min, "max": max}


def calculator(ctx, expression: str):
    if len(expression) > 300:
        raise ValueError("expression too long")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            r = ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(r) > 100:
                raise ValueError("exponent too large")
            return _OPS[type(n.op)](ev(n.left), r)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS:
            return _FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise ValueError(f"unsupported expression element: {type(n).__name__}")

    return {"expression": expression, "result": ev(ast.parse(expression.replace("^", "**"), mode="eval"))}


def web_search(ctx, query: str, max_results: int = 5):
    if settings.tavily_api_key:
        r = httpx.post("https://api.tavily.com/search", json={"api_key": settings.tavily_api_key, "query": query, "max_results": min(max_results, 8)}, timeout=20)
        r.raise_for_status()
        return {"provider": "tavily", "results": [{"title": x.get("title"), "url": x.get("url"), "snippet": (x.get("content") or "")[:500]} for x in r.json().get("results", [])]}
    if settings.brave_api_key:
        r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": min(max_results, 8)}, headers={"X-Subscription-Token": settings.brave_api_key}, timeout=20)
        r.raise_for_status()
        return {"provider": "brave", "results": [{"title": x.get("title"), "url": x.get("url"), "snippet": (x.get("description") or "")[:500]} for x in r.json().get("web", {}).get("results", [])]}
    raise ToolDenied("No web search provider configured. Set TAVILY_API_KEY or BRAVE_API_KEY to enable web_search.")


def search_knowledge(ctx, query: str, top_k: int = 4):
    hits = knowledge.search_chunks(ctx.db, ctx.workspace_id, query, min(int(top_k), 8))
    return {"query": query, "results": [{"document": h["document"], "score": h["score"], "text": h["text"][:800]} for h in hits]}


def read_document(ctx, document: str, max_chars: int = 6000):
    q = select(Document).where(Document.workspace_id == ctx.workspace_id)
    q = q.where(Document.id == int(document)) if str(document).isdigit() else q.where(Document.filename == document)
    d = ctx.db.scalar(q)
    if not d:
        raise ValueError(f"Document '{document}' not found in this workspace")
    return {"document": d.filename, "kind": d.kind, "text": d.text[: min(int(max_chars), 20000)], "truncated": len(d.text) > max_chars}


def _load_df(doc: Document) -> pd.DataFrame:
    return pd.read_csv(io.StringIO(doc.raw or ""))


def csv_analysis(ctx, operation: str = "describe", dataset: str | None = None, column: str | None = None, by: str | None = None, agg: str = "sum"):
    docs = permitted_datasets(ctx)
    if not docs:
        raise ValueError("No permitted CSV datasets in this workspace")
    doc = next((d for d in docs if dataset in (None, d.filename, _table_name(d.filename), str(d.id))), None)
    if not doc:
        raise ToolDenied(f"Dataset '{dataset}' is not permitted for this agent")
    df = _load_df(doc)
    if operation == "describe":
        return {"dataset": doc.filename, "rows": len(df), "columns": {c: str(t) for c, t in df.dtypes.items()}, "summary": json.loads(df.describe(include="all").fillna("").astype(str).to_json())}
    if operation == "value_counts" and column in df.columns:
        return {"dataset": doc.filename, "column": column, "counts": df[column].value_counts().head(20).to_dict()}
    if operation == "groupby" and by in df.columns and column in df.columns and agg in ("sum", "mean", "count", "min", "max"):
        return {"dataset": doc.filename, "result": df.groupby(by)[column].agg(agg).round(4).sort_values(ascending=False).head(50).to_dict()}
    raise ValueError("operation must be describe | value_counts(column) | groupby(by, column, agg)")


def sql_query(ctx, sql: str, max_rows: int = 200):
    docs = permitted_datasets(ctx)
    if not docs:
        raise ValueError("No permitted datasets")
    con = sqlite3.connect(":memory:")
    try:
        for d in docs:
            _load_df(d).to_sql(_table_name(d.filename), con, index=False)

        def auth(action, *args):
            return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION) else sqlite3.SQLITE_DENY

        con.set_authorizer(auth)  # read-only: anything but SELECT/READ/FUNCTION is denied by the engine itself
        deadline = time.time() + 5
        con.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 10000)
        if ";" in sql.strip().rstrip(";"):
            raise ValueError("Only one statement is allowed")
        try:
            cur = con.execute(sql)
        except sqlite3.DatabaseError as e:
            raise ValueError(f"SQL error: {e}")
        cols = [c[0] for c in cur.description or []]
        rows = cur.fetchmany(min(int(max_rows), 1000))
        return {"columns": cols, "rows": rows, "row_count": len(rows)}
    finally:
        con.close()


def python_exec(ctx, code: str):
    try:
        res = run_python(code)
    except SandboxViolation as e:
        raise ToolDenied(f"Sandbox policy: {e}")
    if not res.get("ok"):
        raise ValueError(res.get("error") or "execution failed")
    return {"stdout": res.get("stdout", "")}


def json_output(ctx, data, schema: dict | None = None):
    schema = schema or ctx.agent.output_schema
    if isinstance(data, str):
        data = json.loads(data)
    if schema:
        errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(data), key=lambda e: list(e.path))
        if errs:
            return {"valid": False, "errors": [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errs[:10]], "data": data}
    return {"valid": True, "data": data}


def save_memory(ctx, content: str):
    m = knowledge.add_memory(ctx.db, ctx.workspace_id, "workflow", content, agent_id=ctx.agent.id, workflow_id=ctx.workflow_id, execution_id=ctx.execution_id, meta={"source": "save_memory tool"})
    return {"saved": True, "memory_id": m.id}


TOOLS = {
    "calculator": {"fn": calculator, "description": "Evaluate an arithmetic expression safely (+ - * / ** % sqrt abs round min max).",
                   "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}},
    "web_search": {"fn": web_search, "description": "Search the web through the configured provider (Tavily or Brave).",
                   "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}}, "required": ["query"]}},
    "search_knowledge": {"fn": search_knowledge, "description": "Vector search over this workspace's knowledge base documents.",
                         "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "top_k": {"type": "integer"}}, "required": ["query"]}},
    "read_document": {"fn": read_document, "description": "Read the extracted text of a workspace document by id or filename.",
                      "parameters": {"type": "object", "properties": {"document": {"type": "string"}, "max_chars": {"type": "integer"}}, "required": ["document"]}},
    "csv_analysis": {"fn": csv_analysis, "description": "Analyse a permitted CSV dataset: describe | value_counts(column) | groupby(by, column, agg).",
                     "parameters": {"type": "object", "properties": {"operation": {"type": "string"}, "dataset": {"type": "string"}, "column": {"type": "string"}, "by": {"type": "string"}, "agg": {"type": "string"}}, "required": ["operation"]}},
    "sql_query": {"fn": sql_query, "description": "Run one read-only SQL SELECT over permitted datasets.",
                  "parameters": {"type": "object", "properties": {"sql": {"type": "string"}, "max_rows": {"type": "integer"}}, "required": ["sql"]}},
    "python_exec": {"fn": python_exec, "description": "Run a short Python snippet in a restricted sandbox (no network, no files; math/statistics/json/re/datetime/collections/itertools allowed). Print results.",
                    "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}},
    "json_output": {"fn": json_output, "description": "Validate structured JSON output against a JSON Schema (defaults to the agent's output schema).",
                    "parameters": {"type": "object", "properties": {"data": {}, "schema": {"type": "object"}}, "required": ["data"]}},
    "save_memory": {"fn": save_memory, "description": "Save an important fact to this workflow's long-term memory.",
                    "parameters": {"type": "object", "properties": {"content": {"type": "string"}}, "required": ["content"]}},
}
DEFAULT_ENABLED = list(TOOLS)


def workspace_enabled(db: Session, ws_id: int) -> list[str]:
    ws = db.get(Workspace, ws_id)
    return (ws.settings or {}).get("enabled_tools", DEFAULT_ENABLED)


def specs_for(ctx: ToolContext) -> list[dict]:
    enabled = set(workspace_enabled(ctx.db, ctx.workspace_id))
    out = []
    for name in ctx.agent.tools or []:
        if name not in TOOLS or name not in enabled:
            continue
        desc = TOOLS[name]["description"]
        if name in ("sql_query", "csv_analysis"):
            tables = []
            for d in permitted_datasets(ctx):
                try:
                    cols = list(pd.read_csv(io.StringIO(d.raw or ""), nrows=5).columns)
                except Exception:
                    cols = []
                tables.append(f"{_table_name(d.filename)}({', '.join(cols)})")
            desc += " Tables: " + "; ".join(tables) if tables else " (no datasets uploaded)"
        out.append({"name": name, "description": desc, "parameters": TOOLS[name]["parameters"]})
    return out


def run_tool(ctx: ToolContext, name: str, args: dict) -> dict:
    """Execute a tool call after permission checks. Never raises: returns {ok, result|error}."""
    if name not in TOOLS:
        return {"ok": False, "error": f"Unknown tool '{name}'"}
    if name not in (ctx.agent.tools or []):
        return {"ok": False, "error": f"Permission denied: agent '{ctx.agent.name}' is not allowed to use '{name}'"}
    if name not in workspace_enabled(ctx.db, ctx.workspace_id):
        return {"ok": False, "error": f"Permission denied: tool '{name}' is disabled in this workspace"}
    t0 = time.perf_counter()
    try:
        clean = {k: v for k, v in (args or {}).items() if k in TOOLS[name]["parameters"]["properties"]}
        result = TOOLS[name]["fn"](ctx, **clean)
        return {"ok": True, "result": result, "ms": round((time.perf_counter() - t0) * 1000, 1)}
    except ToolDenied as e:
        return {"ok": False, "error": str(e), "denied": True}
    except TypeError as e:
        return {"ok": False, "error": f"Bad arguments: {e}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:500]}", "ms": round((time.perf_counter() - t0) * 1000, 1)}
