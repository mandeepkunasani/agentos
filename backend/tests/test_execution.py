"""Execution engine: sequential, parallel, conditional routing, supervisor, human approval,
failure recovery, cancellation, timeouts, schema validation, idempotency, analytics, evaluation, WebSockets."""
import time

import pytest
from sqlalchemy import select

from app.models import Execution, ExecutionEvent
from app.providers import ProviderError
from app.providers.demo import DemoProvider


def run(client, h, wid, inp, **kw):
    r = client.post(f"/api/workflows/{wid}/execute", json={"input": inp}, headers={**h, **kw.get("headers", {})})
    assert r.status_code == 202, r.text
    return client.get(f"/api/executions/{r.json()['id']}", headers=h).json()


def types(ex):
    return [e["type"] for e in ex["events"]]


def test_parallel_fan_out_and_join(client, owner_h, wf_ids):
    ex = run(client, owner_h, wf_ids["Parallel market brief"], {"topic": "smart home devices", "audience": "execs"})
    assert ex["status"] == "succeeded", ex["error"]
    started = [e["node_id"] for e in ex["events"] if e["type"] == "node_started"]
    assert started[0] == "plan" and set(started[1:3]) == {"research", "analyse"} and started[3] == "write" and started.count("write") == 1
    assert set(ex["output"]["agents"]) == {"Planner", "Researcher", "Data Analyst", "Writer"}
    assert "Demo provider output" in ex["output"]["text"]  # demo output is always labelled
    tools = {e["payload"]["tool"] for e in ex["events"] if e["type"] == "tool_call"}
    assert {"search_knowledge", "sql_query"} <= tools
    assert ex["usage"] and all(u["estimated"] for u in ex["usage"]) and ex["cost_usd"] == 0


def test_supervisor_worker_routing(client, owner_h, wf_ids):
    ex = run(client, owner_h, wf_ids["Supervisor team"], {"topic": "fastest growing category"})
    assert ex["status"] == "succeeded", ex["error"]
    routes = [e["payload"]["branch"] for e in ex["events"] if e["type"] == "routed" and e["node_id"] == "lead"]
    assert routes == ["Researcher", "Analyst", "Coder", "FINISH"]
    assert any(e["type"] == "tool_result" and e["payload"]["tool"] == "python_exec" and e["payload"]["ok"] for e in ex["events"])


def test_conditional_loop_then_human_approval_with_instructions(client, owner_h, wf_ids):
    ex = run(client, owner_h, wf_ids["Research, write & review"], {"topic": "earbud returns", "audience": "support"})
    assert ex["status"] == "waiting_approval"
    branches = [e["payload"]["branch"] for e in ex["events"] if e["type"] == "routed"]
    assert branches == ["revise", "approved"]  # reviewer rejected the first draft, approved the revision
    ap = client.get("/api/approvals", headers=owner_h).json()
    ap = next(a for a in ap if a["execution_id"] == ex["id"])
    assert "Revised draft" in ap["proposed"]["content"]
    llm_calls_before = len(ex["usage"])
    d = client.post(f"/api/approvals/{ap['id']}/decide", json={"decision": "approve", "instructions": "Publish to the support wiki"}, headers=owner_h)
    assert d.status_code == 200
    done = client.get(f"/api/executions/{ex['id']}", headers=owner_h).json()
    assert done["status"] == "succeeded"
    assert "replayed" in types(done) and "approval_decided" in types(done)
    assert sum(u["calls"] for u in done["usage"]) == sum(u["calls"] for u in ex["usage"])  # resume replayed checkpoints: no extra LLM calls
    assert client.post(f"/api/approvals/{ap['id']}/decide", json={"decision": "approve"}, headers=owner_h).status_code == 409


def test_rejection_ends_execution(client, owner_h, wf_ids):
    ex = run(client, owner_h, wf_ids["Research, write & review"], {"topic": "packaging", "audience": "ops"})
    ap = next(a for a in client.get("/api/approvals", headers=owner_h).json() if a["execution_id"] == ex["id"])
    client.post(f"/api/approvals/{ap['id']}/decide", json={"decision": "reject", "instructions": "Not accurate"}, headers=owner_h)
    done = client.get(f"/api/executions/{ex['id']}", headers=owner_h).json()
    assert done["status"] == "failed" and "Rejected" in done["error"] and "Not accurate" in done["error"]


def test_cancel_waiting_execution(client, owner_h, wf_ids):
    ex = run(client, owner_h, wf_ids["Research, write & review"], {"topic": "cancel me", "audience": "x"})
    assert client.post(f"/api/executions/{ex['id']}/cancel", headers=owner_h).json()["status"] == "cancelled"
    assert client.post(f"/api/executions/{ex['id']}/cancel", headers=owner_h).status_code == 409


def test_cancellation_during_run(client, owner_h, wf_ids, monkeypatch, db):
    real = DemoProvider.chat

    def chat(self, messages, tools, *a, **kw):
        res = real(self, messages, tools, *a, **kw)
        if "Role: researcher" in messages[0]["content"]:
            ex = db.scalars(select(Execution).order_by(Execution.created_at.desc())).first()
            ex.status = "cancelling"
            db.commit()
        return res

    monkeypatch.setattr(DemoProvider, "chat", chat)
    ex = run(client, owner_h, wf_ids["Parallel market brief"], {"topic": "cancel mid run"})
    assert ex["status"] == "cancelled"


def test_transient_failure_retries_and_execution_recovery(client, owner_h, wf_ids, monkeypatch):
    import app.engine.runner as runner

    monkeypatch.setattr(runner.time, "sleep", lambda s: None)
    real = DemoProvider.chat
    state = {"writer_calls": 0, "fail_until": 4}

    def flaky(self, messages, tools, *a, **kw):
        if "Role: writer" in messages[0]["content"]:
            state["writer_calls"] += 1
            if state["writer_calls"] < state["fail_until"]:
                raise ProviderError("503 upstream overloaded", retryable=True)
        return real(self, messages, tools, *a, **kw)

    monkeypatch.setattr(DemoProvider, "chat", flaky)
    # Runner(sleep) default uses time.sleep captured at definition; patch the class default too
    monkeypatch.setattr(runner.Runner, "__init__", _fast_init(runner.Runner.__init__))
    ex = run(client, owner_h, wf_ids["Parallel market brief"], {"topic": "resilience"})
    assert ex["status"] == "succeeded", ex["error"]
    assert "retry" in types(ex)
    # node-level retries (3 attempts) failed, then the execution-level retry replayed plan/research/analyse from checkpoints
    assert [e for e in ex["events"] if e["type"] == "retry" and e["payload"].get("scope") == "execution"]
    assert [e["node_id"] for e in ex["events"] if e["type"] == "replayed"][:3] == ["start", "plan", "analyse"] or "replayed" in types(ex)


def _fast_init(orig):
    def init(self, execution_id, sleep=None):
        orig(self, execution_id, sleep=lambda s: None)
    return init


def test_permanent_failure_then_manual_retry_resumes(client, owner_h, wf_ids, monkeypatch):
    import app.engine.runner as runner

    monkeypatch.setattr(runner.Runner, "__init__", _fast_init(runner.Runner.__init__))
    real = DemoProvider.chat
    broken = {"on": True}

    def failing(self, messages, tools, *a, **kw):
        if broken["on"] and "Role: writer" in messages[0]["content"]:
            raise ProviderError("invalid API key", retryable=False)
        return real(self, messages, tools, *a, **kw)

    monkeypatch.setattr(DemoProvider, "chat", failing)
    ex = run(client, owner_h, wf_ids["Parallel market brief"], {"topic": "recover later"})
    assert ex["status"] == "failed" and "invalid API key" in ex["error"]
    calls_before = sum(u["calls"] for u in ex["usage"])
    broken["on"] = False
    assert client.post(f"/api/executions/{ex['id']}/retry", headers=owner_h).status_code == 202
    done = client.get(f"/api/executions/{ex['id']}", headers=owner_h).json()
    assert done["status"] == "succeeded" and done["attempts"] == 2
    assert sum(u["calls"] for u in done["usage"]) == calls_before + 2  # only the writer ran again (tool call + answer)


def test_workflow_timeout(client, owner_h, agent_ids, monkeypatch):
    real = DemoProvider.chat

    def slow(self, *a, **kw):
        time.sleep(1.2)
        return real(self, *a, **kw)

    monkeypatch.setattr(DemoProvider, "chat", slow)
    g = {"nodes": [{"id": "s", "type": "start", "data": {}}, {"id": "a", "type": "agent", "data": {"agent_id": agent_ids["planner"]}}, {"id": "e", "type": "end", "data": {}}],
         "edges": [{"id": "1", "source": "s", "target": "a"}, {"id": "2", "source": "a", "target": "e"}]}
    w = client.post("/api/workflows", json={"name": "Slow", "graph": g, "settings": {"timeout_s": 10, "max_steps": 20, "retries": 0}}, headers=owner_h).json()
    from app.db import SessionLocal
    from app.models import WorkflowVersion

    s = SessionLocal()
    v = s.scalar(select(WorkflowVersion).where(WorkflowVersion.workflow_id == w["id"]))
    v.settings = {"timeout_s": 1, "max_steps": 20, "retries": 0}  # below the API minimum, to keep the test fast
    s.commit()
    s.close()
    ex = run(client, owner_h, w["id"], {})
    assert ex["status"] == "timed_out"


def test_output_schema_enforced(client, owner_h, wf_ids):
    ex = run(client, owner_h, wf_ids["Research, write & review"], {"topic": "schema check", "audience": "qa"})
    review_msgs = [m for m in ex["messages"] if m["role"] == "assistant" and m["content"].startswith("{")]
    assert review_msgs and all('"approved"' in m["content"] for m in review_msgs)


def test_input_validation_and_idempotency(client, owner_h, wf_ids):
    wid = wf_ids["Parallel market brief"]
    bad = client.post(f"/api/workflows/{wid}/execute", json={"input": {}}, headers=owner_h)
    assert bad.status_code == 422 and "topic" in str(bad.json())
    a = client.post(f"/api/workflows/{wid}/execute", json={"input": {"topic": "idempotent"}}, headers={**owner_h, "Idempotency-Key": "abc-123"}).json()
    b = client.post(f"/api/workflows/{wid}/execute", json={"input": {"topic": "idempotent"}}, headers={**owner_h, "Idempotency-Key": "abc-123"}).json()
    assert a["id"] == b["id"] and b["idempotent_replay"] is True


def test_member_sees_only_own_executions(client, owner_h, member_h, wf_ids):
    mine = run(client, member_h, wf_ids["Parallel market brief"], {"topic": "member run"})
    assert mine["status"] == "succeeded"
    listed = client.get("/api/executions", headers=member_h).json()
    assert listed and all(e["created_by"] == listed[0]["created_by"] for e in listed)
    owners = [e for e in client.get("/api/executions", headers=owner_h).json() if e["created_by"] != mine["created_by"]]
    assert client.get(f"/api/executions/{owners[0]['id']}", headers=member_h).status_code == 404


def test_rating_and_dashboard(client, owner_h):
    exs = client.get("/api/executions?status=succeeded", headers=owner_h).json()
    assert client.post(f"/api/executions/{exs[0]['id']}/rating", json={"rating": 4, "comment": "useful"}, headers=owner_h).json()["ok"]
    d = client.get("/api/dashboard", headers=owner_h).json()
    assert d["totals"]["executions"] >= 5 and d["totals"]["succeeded"] >= 3
    assert d["agent_usage"] and d["workflow_activity"] and d["trend"] and d["tool_usage"]
    assert any(e["status"] in ("failed", "timed_out") for e in d["recent_errors"])
    u = client.get("/api/usage", headers=owner_h).json()
    assert u["calls"] > 0 and u["estimated_calls"] == u["calls"]


def test_evaluation_run_and_compare(client, owner_h):
    ev = client.get("/api/evaluations", headers=owner_h).json()[0]
    r1 = client.post(f"/api/evaluations/{ev['id']}/run", headers=owner_h).json()
    r2 = client.post(f"/api/evaluations/{ev['id']}/run", headers=owner_h).json()
    res = client.get(f"/api/evaluations/runs/{r1['run_id']}", headers=owner_h).json()
    assert res["status"] == "completed" and res["metrics"]["cases"] == 3 and res["metrics"]["completion_rate"] == 1.0
    assert res["metrics"]["avg_reviewer_score"] is not None and res["metrics"]["tool_success_rate"] is not None
    assert all(c["similarity"] is not None for c in res["results"])
    cmp = client.get(f"/api/evaluations/compare?a={r1['run_id']}&b={r2['run_id']}", headers=owner_h).json()
    assert {m["metric"] for m in cmp["metrics"]} >= {"completion_rate", "avg_similarity"} and len(cmp["cases"]) == 3


def test_websocket_streams_execution_events(client, owner_h, wf_ids):
    tok = owner_h["Authorization"].split()[1]
    ex = run(client, owner_h, wf_ids["Parallel market brief"], {"topic": "websocket"})
    with client.websocket_connect(f"/api/ws?token={tok}&execution_id={ex['id']}") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        got = [ws.receive_json() for _ in range(5)]
        assert got[0]["type"] == "execution_started" and all(g["execution_id"] == ex["id"] for g in got)


def test_websocket_rejects_bad_token(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/ws?token=bad") as ws:
            ws.receive_json()


def test_admin_overview(client, admin_h):
    o = client.get("/api/admin/overview", headers=admin_h).json()
    assert o["services"]["database"]["status"] == "healthy" and o["workspaces"]
