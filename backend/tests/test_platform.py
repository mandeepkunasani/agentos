"""Auth, permissions, agents, workflow validation, tools, memory and analytics."""
import io

import pytest
from sqlalchemy import select

from app.engine.graph import validate_graph
from app.models import Agent
from app.services import knowledge
from app.tools.registry import ToolContext, run_tool
from app.tools.sandbox import SandboxViolation, check_code, run_python
from tests.conftest import login


# ---------------- auth & permissions ----------------
def test_register_creates_owned_workspace(client):
    r = client.post("/api/auth/register", json={"email": "new@example.com", "full_name": "New Person", "password": "Password123", "workspace_name": "Acme"})
    assert r.status_code == 201
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = client.get("/api/auth/me", headers=h).json()
    assert me["workspaces"][0]["name"] == "Acme" and me["workspaces"][0]["role"] == "owner"
    assert client.post("/api/auth/register", json={"email": "new@example.com", "full_name": "Dup", "password": "Password123"}).status_code == 409
    assert client.post("/api/auth/register", json={"email": "weak@example.com", "full_name": "Weak", "password": "short"}).status_code == 422


def test_login_refresh_rotation_and_logout(client):
    t = client.post("/api/auth/login", json={"email": "owner@agentos.local", "password": "Owner@12345"}).json()
    assert client.post("/api/auth/login", json={"email": "owner@agentos.local", "password": "nope"}).status_code == 401
    r2 = client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r2.status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401  # rotated
    client.post("/api/auth/logout", json={"refresh_token": r2.json()["refresh_token"]})
    assert client.post("/api/auth/refresh", json={"refresh_token": r2.json()["refresh_token"]}).status_code == 401


def test_role_permissions(client, member_h, owner_h, admin_h):
    assert client.get("/api/agents").status_code == 401
    assert client.post("/api/agents/from-template/writer", headers=member_h).status_code == 403
    assert client.post("/api/workflows", json={"name": "xx", "graph": {"nodes": [], "edges": []}}, headers=member_h).status_code == 403
    assert client.get("/api/agents", headers=member_h).status_code == 200
    assert client.get("/api/admin/users", headers=owner_h).status_code == 403
    assert client.get("/api/admin/users", headers=admin_h).status_code == 200
    assert client.get("/api/usage", headers=member_h).status_code == 403


def test_workspace_isolation(client, owner_h, wf_ids):
    r = client.post("/api/auth/register", json={"email": "other@example.com", "full_name": "Other Org", "password": "Password123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/api/agents", headers=h).json() == []
    wid = wf_ids["Parallel market brief"]
    assert client.get(f"/api/workflows/{wid}", headers=h).status_code == 404
    assert client.post(f"/api/workflows/{wid}/execute", json={"input": {"topic": "x y z"}}, headers=h).status_code == 404
    assert client.get("/api/documents", headers=h).json() == []
    assert client.get("/api/knowledge/search?q=earbuds", headers=h).json()["results"] == []
    assert client.get("/api/agents", headers={**h, "X-Workspace-Id": "1"}).status_code == 403


# ---------------- agents ----------------
def test_agent_create_edit_and_validation(client, owner_h):
    body = {"name": "Summariser", "role": "writer", "system_prompt": "Summarise.", "objectives": ["Be brief"], "provider": "demo", "model": "demo-local",
            "tools": ["search_knowledge"], "output_schema": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}
    a = client.post("/api/agents", json=body, headers=owner_h)
    assert a.status_code == 201
    aid = a.json()["id"]
    body["temperature"] = 0.9
    body["tools"] = ["search_knowledge", "calculator"]
    up = client.put(f"/api/agents/{aid}", json=body, headers=owner_h).json()
    assert up["temperature"] == 0.9 and up["tools"] == ["search_knowledge", "calculator"]
    assert client.post("/api/agents", json={**body, "provider": "openai", "model": "demo-local"}, headers=owner_h).status_code == 422
    assert client.post("/api/agents", json={**body, "tools": ["shell"]}, headers=owner_h).status_code == 422
    assert client.post("/api/agents", json={**body, "output_schema": {"type": "nonsense"}}, headers=owner_h).status_code == 422
    dup = client.post(f"/api/agents/{aid}/duplicate", headers=owner_h).json()
    assert dup["name"] == "Summariser (copy)"
    assert client.delete(f"/api/agents/{dup['id']}", headers=owner_h).status_code == 204


def test_templates_and_providers(client, owner_h):
    t = client.get("/api/agents/templates", headers=owner_h).json()
    assert {"researcher", "planner", "coder", "analyst", "reviewer", "writer"} <= set(t)
    p = {x["name"]: x for x in client.get("/api/providers", headers=owner_h).json()}
    assert p["demo"]["available"] and p["demo"]["is_demo"] and not p["openai"]["available"]


# ---------------- workflow validation ----------------
def _g(nodes, edges):
    return {"nodes": [{"id": i, "type": t, "data": d} for i, t, d in nodes], "edges": [{"id": f"{s}{t}", "source": s, "target": t, **({"label": l} if l else {})} for s, t, l in edges]}


def test_graph_validation_rules():
    ok = _g([("s", "start", {}), ("a", "agent", {"agent_id": 1}), ("e", "end", {})], [("s", "a", None), ("a", "e", None)])
    assert validate_graph(ok, {1}) == []
    assert "exactly one Start" in " ".join(validate_graph(_g([("a", "agent", {"agent_id": 1}), ("e", "end", {})], [("a", "e", None)]), {1}))
    assert "choose an agent" in " ".join(validate_graph(ok, {2}))
    loop = _g([("s", "start", {}), ("a", "agent", {"agent_id": 1}), ("b", "agent", {"agent_id": 1}), ("e", "end", {})], [("s", "a", None), ("a", "b", None), ("b", "a", None), ("b", "e", None)])
    assert any("Loops must go through" in x for x in validate_graph(loop, {1}))
    cond = _g([("s", "start", {}), ("a", "agent", {"agent_id": 1}), ("c", "condition", {"rules": [], "default": "nope"}), ("e", "end", {})], [("s", "a", None), ("a", "c", None), ("c", "e", "done"), ("c", "a", "again")])
    assert any("default branch" in x for x in validate_graph(cond, {1}))
    orphan = _g([("s", "start", {}), ("a", "agent", {"agent_id": 1}), ("x", "agent", {"agent_id": 1}), ("e", "end", {})], [("s", "a", None), ("a", "e", None), ("x", "e", None)])
    assert any("unreachable" in x for x in validate_graph(orphan, {1}))
    sup = _g([("s", "start", {}), ("v", "supervisor", {"agent_id": 1, "workers": ["w"]}), ("w", "agent", {"agent_id": 1}), ("e", "end", {})], [("s", "v", None), ("v", "w", None), ("v", "e", "FINISH")])
    assert any("edge back" in x for x in validate_graph(sup, {1}))


def test_workflow_crud_versions_and_validate_endpoint(client, owner_h, agent_ids):
    g = _g([("s", "start", {}), ("a", "agent", {"agent_id": agent_ids["writer"], "instruction": "Write about {topic}"}), ("e", "end", {})], [("s", "a", None), ("a", "e", None)])
    assert client.post("/api/workflows/validate", json={"name": "tt", "graph": g}, headers=owner_h).json()["valid"]
    bad = client.post("/api/workflows", json={"name": "bad", "graph": {"nodes": [], "edges": []}}, headers=owner_h)
    assert bad.status_code == 422 and bad.json()["detail"]["errors"]
    w = client.post("/api/workflows", json={"name": "Solo writer", "graph": g, "input_schema": {"type": "object", "required": ["topic"]}}, headers=owner_h).json()
    w2 = client.put(f"/api/workflows/{w['id']}", json={"name": "Solo writer v2", "graph": g, "input_schema": {"type": "object", "required": ["topic"]}}, headers=owner_h).json()
    assert w2["version"] == 2
    assert len(client.get(f"/api/workflows/{w['id']}", headers=owner_h).json()["versions"]) == 2
    d = client.post(f"/api/workflows/{w['id']}/duplicate", headers=owner_h)
    assert d.status_code == 201 and d.json()["name"].endswith("(copy)")


# ---------------- tools ----------------
@pytest.fixture
def analyst_ctx(db):
    a = db.scalar(select(Agent).where(Agent.template_key == "analyst", Agent.workspace_id == 1))
    return ToolContext(db, 1, a, None, None)


def test_tool_permissions(db, analyst_ctx):
    assert run_tool(analyst_ctx, "python_exec", {"code": "print(1)"})["error"].startswith("Permission denied")
    assert run_tool(analyst_ctx, "shell", {})["ok"] is False
    ok = run_tool(analyst_ctx, "calculator", {"expression": "(120 * 3) / 4 + 2**3"})
    assert ok["ok"] and ok["result"]["result"] == 98.0
    from app.models import Workspace

    ws = db.get(Workspace, 1)
    ws.settings = {"enabled_tools": ["sql_query", "csv_analysis"]}
    db.commit()
    try:
        assert "disabled in this workspace" in run_tool(analyst_ctx, "calculator", {"expression": "1+1"})["error"]
    finally:
        ws.settings = {}
        db.commit()


def test_sql_tool_is_read_only(analyst_ctx):
    r = run_tool(analyst_ctx, "sql_query", {"sql": "SELECT category, SUM(revenue) AS rev FROM northwind_sales GROUP BY category ORDER BY rev DESC"})
    assert r["ok"] and r["result"]["rows"][0][0] == "smart_home"
    for sql in ("DELETE FROM northwind_sales", "DROP TABLE northwind_sales", "INSERT INTO northwind_sales VALUES (1,2,3,4,5)", "ATTACH DATABASE '/tmp/x.db' AS x", "SELECT 1; SELECT 2"):
        assert run_tool(analyst_ctx, "sql_query", {"sql": sql})["ok"] is False, sql


def test_csv_analysis(analyst_ctx):
    r = run_tool(analyst_ctx, "csv_analysis", {"operation": "groupby", "by": "region", "column": "units", "agg": "sum"})
    assert r["ok"] and set(r["result"]["result"]) == {"north", "south"}


@pytest.mark.parametrize("code", ["import os\nos.system('id')", "open('/etc/passwd').read()", "().__class__.__bases__[0].__subclasses__()", "import subprocess", "eval('1')",
                                  "from os import path", "__import__('os')", "getattr(1, 'real')"])
def test_sandbox_blocks_dangerous_code(code):
    with pytest.raises(SandboxViolation):
        check_code(code)


def test_sandbox_runs_safe_code_with_limits():
    r = run_python("import statistics\nprint(statistics.mean([1, 2, 3, 4]))")
    assert r["ok"] and r["stdout"].strip() == "2.5"
    loop = run_python("while True:\n    pass")
    assert not loop["ok"] and ("timeout" in loop["error"].lower() or "killed" in loop["error"].lower() or loop["error"])


def test_json_output_tool(db, agent_ids):
    rev = db.get(Agent, agent_ids["reviewer"])
    rev.tools = ["json_output"]
    ctx = ToolContext(db, 1, rev)
    good = run_tool(ctx, "json_output", {"data": {"approved": True, "score": 9, "feedback": "ok"}})
    bad = run_tool(ctx, "json_output", {"data": {"approved": "yes"}})
    assert good["result"]["valid"] and not bad["result"]["valid"]
    rev.tools = []
    db.commit()


# ---------------- knowledge & memory ----------------
def test_knowledge_upload_and_vector_search(client, owner_h):
    doc = "# Shipping policy\n\nOrders ship within two business days. Express shipping to Chennai takes one day.\n\nInternational orders may take ten days."
    r = client.post("/api/documents", files={"file": ("shipping.md", io.BytesIO(doc.encode()), "text/markdown")}, headers=owner_h)
    assert r.status_code == 201 and r.json()["chunk_count"] >= 1
    res = client.get("/api/knowledge/search?q=how long does express shipping take", headers=owner_h).json()["results"]
    assert res[0]["document"] == "shipping.md"
    assert client.post("/api/documents", files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")}, headers=owner_h).status_code == 415
    assert client.post("/api/documents", files={"file": ("fake.pdf", io.BytesIO(b"hello"), "application/pdf")}, headers=owner_h).status_code == 415


def test_memory_retrieval_and_deletion(client, owner_h, db):
    for c in ("The CFO prefers charts over tables.", "Quarterly reviews happen in March.", "Customers in the north region buy more wearables."):
        client.post("/api/memories", json={"content": c, "scope": "workflow"}, headers=owner_h)
    hits = client.get("/api/memories?q=which region buys wearables&scope=workflow&limit=1", headers=owner_h).json()
    assert "wearables" in hits[0]["content"]
    assert client.delete(f"/api/memories/{hits[0]['id']}", headers=owner_h).status_code == 204
    assert hits[0]["id"] not in {m["id"] for m in client.get("/api/memories?scope=workflow&limit=200", headers=owner_h).json()}


def test_local_embeddings_are_normalised_and_lexical():
    a, b, c = knowledge.embed_local("earbud fit returns"), knowledge.embed_local("returns for earbuds due to fit"), knowledge.embed_local("thermostat energy saving")
    import numpy as np

    assert abs(np.linalg.norm(a) - 1) < 1e-5 and np.dot(a, b) > np.dot(a, c)


def test_rate_limit():
    from fastapi import HTTPException

    from app.infra import rate_limit

    rate_limit("ao-test", 1)
    with pytest.raises(HTTPException):
        rate_limit("ao-test", 1)
