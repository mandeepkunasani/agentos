"""Evaluation centre, dashboard analytics, usage analytics and admin endpoints."""
import threading
from collections import Counter, defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..infra import get_redis
from ..models import (Agent, AuditLog, Evaluation, EvaluationRun, Execution, ExecutionEvent, HumanRating, Membership, UsageRecord, User, Workflow, Workspace,
                      utcnow)
from ..providers import provider_catalog
from ..security import Ctx, audit, get_ctx, require_admin
from ..services.evaluation import aggregate, execute_evaluation_run

router = APIRouter(tags=["evaluation, analytics & admin"])
settings = get_settings()


# ---------------- evaluations ----------------
class EvalIn(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    workflow_id: int
    cases: list[dict] = Field(min_length=1, max_length=50)
    reviewer_agent_id: int | None = None


def ev_out(db, e: Evaluation) -> dict:
    runs = list(db.scalars(select(EvaluationRun).where(EvaluationRun.evaluation_id == e.id).order_by(EvaluationRun.id.desc())))
    wf = db.get(Workflow, e.workflow_id)
    return {"id": e.id, "name": e.name, "workflow_id": e.workflow_id, "workflow": wf.name if wf else None, "cases": e.cases, "reviewer_agent_id": e.reviewer_agent_id,
            "runs": [{"id": r.id, "status": r.status, "workflow_version": r.workflow_version, "metrics": r.metrics, "created_at": r.created_at.isoformat()} for r in runs]}


@router.get("/evaluations")
def list_evals(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return [ev_out(db, e) for e in db.scalars(select(Evaluation).where(Evaluation.workspace_id == ctx.ws_id).order_by(Evaluation.id))]


@router.post("/evaluations", status_code=201)
def create_eval(body: EvalIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    wf = db.get(Workflow, body.workflow_id)
    if not wf or wf.workspace_id != ctx.ws_id:
        raise HTTPException(422, "Workflow not in this workspace")
    if body.reviewer_agent_id:
        a = db.get(Agent, body.reviewer_agent_id)
        if not a or a.workspace_id != ctx.ws_id:
            raise HTTPException(422, "Reviewer agent not in this workspace")
    for i, c in enumerate(body.cases):
        if not isinstance(c.get("input"), dict):
            raise HTTPException(422, f"Case {i + 1}: 'input' must be an object")
    e = Evaluation(workspace_id=ctx.ws_id, created_by=ctx.user.id, **body.model_dump())
    db.add(e)
    db.commit()
    return ev_out(db, e)


@router.put("/evaluations/{eid}")
def update_eval(eid: int, body: EvalIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    e = db.get(Evaluation, eid)
    if not e or e.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Evaluation not found")
    for k, v in body.model_dump().items():
        setattr(e, k, v)
    db.commit()
    return ev_out(db, e)


@router.post("/evaluations/{eid}/run", status_code=202)
def run_eval(eid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    e = db.get(Evaluation, eid)
    if not e or e.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Evaluation not found")
    wf = db.get(Workflow, e.workflow_id)
    r = EvaluationRun(evaluation_id=e.id, workspace_id=ctx.ws_id, workflow_version=wf.current_version, created_by=ctx.user.id)
    db.add(r)
    db.commit()
    audit(db, ctx, "evaluation.run", f"evaluation:{e.id}", {"run": r.id})
    if settings.execution_mode == "celery":
        from ..worker import run_evaluation_task

        run_evaluation_task.delay(r.id)
    elif settings.execution_mode == "inline":
        execute_evaluation_run(r.id)
    else:
        threading.Thread(target=execute_evaluation_run, args=(r.id,), daemon=True).start()
    return {"run_id": r.id, "status": "running"}


@router.get("/evaluations/runs/{rid}")
def get_run(rid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    r = db.get(EvaluationRun, rid)
    if not r or r.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Run not found")
    metrics = aggregate(r.results, db) if r.status == "completed" and r.results else r.metrics  # refresh human ratings
    return {"id": r.id, "evaluation_id": r.evaluation_id, "status": r.status, "workflow_version": r.workflow_version, "results": r.results, "metrics": metrics,
            "created_at": r.created_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None}


@router.get("/evaluations/compare")
def compare(a: int, b: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ra, rb = get_run(a, ctx, db), get_run(b, ctx, db)
    keys = sorted(set(ra["metrics"] or {}) | set(rb["metrics"] or {}))
    rows = []
    for k in keys:
        va, vb = (ra["metrics"] or {}).get(k), (rb["metrics"] or {}).get(k)
        rows.append({"metric": k, "a": va, "b": vb, "delta": round(vb - va, 4) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool) else None})
    cases = [{"input": x.get("input"), "a_similarity": x.get("similarity"), "b_similarity": y.get("similarity"), "a_completed": x.get("completed"), "b_completed": y.get("completed"),
              "a_reviewer": (x.get("reviewer") or {}).get("score"), "b_reviewer": (y.get("reviewer") or {}).get("score")} for x, y in zip(ra["results"], rb["results"])]
    return {"a": {"id": a, "version": ra["workflow_version"], "created_at": ra["created_at"]}, "b": {"id": b, "version": rb["workflow_version"], "created_at": rb["created_at"]}, "metrics": rows, "cases": cases}


# ---------------- dashboard ----------------
@router.get("/dashboard")
def dashboard(days: int = Query(14, ge=1, le=90), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    since = utcnow() - timedelta(days=days)
    q = select(Execution).where(Execution.workspace_id == ctx.ws_id, Execution.created_at >= since)
    if not ctx.is_owner:
        q = q.where(Execution.created_by == ctx.user.id)
    exs = list(db.scalars(q))
    ids = [e.id for e in exs]
    status = Counter(e.status for e in exs)
    done = [e.duration_ms for e in exs if e.duration_ms and e.status == "succeeded"]
    wf_names = {w.id: w.name for w in db.scalars(select(Workflow).where(Workflow.workspace_id == ctx.ws_id))}
    agents = {a.id: a.name for a in db.scalars(select(Agent).where(Agent.workspace_id == ctx.ws_id))}
    usage = list(db.scalars(select(UsageRecord).where(UsageRecord.workspace_id == ctx.ws_id, UsageRecord.created_at >= since))) if ctx.is_owner else \
        list(db.scalars(select(UsageRecord).where(UsageRecord.execution_id.in_(ids)))) if ids else []
    agent_use: dict[int, dict] = defaultdict(lambda: {"calls": 0, "tokens": 0, "cost_usd": 0.0})
    for u in usage:
        if u.agent_id:
            a = agent_use[u.agent_id]
            a["calls"] += 1
            a["tokens"] += u.tokens_in + u.tokens_out
            a["cost_usd"] += u.cost_usd
    trend: dict[str, dict] = defaultdict(lambda: {"succeeded": 0, "failed": 0, "other": 0, "tokens": 0})
    for e in exs:
        d = e.created_at.date().isoformat()
        k = e.status if e.status in ("succeeded", "failed") else "other"
        trend[d][k] += 1
        trend[d]["tokens"] += e.tokens_in + e.tokens_out
    tool_events = list(db.scalars(select(ExecutionEvent).where(ExecutionEvent.execution_id.in_(ids), ExecutionEvent.type == "tool_result"))) if ids else []
    tools = defaultdict(lambda: {"calls": 0, "ok": 0})
    for t in tool_events:
        tools[t.payload.get("tool")]["calls"] += 1
        tools[t.payload.get("tool")]["ok"] += 1 if t.payload.get("ok") else 0
    return {
        "window_days": days,
        "totals": {"executions": len(exs), "succeeded": status.get("succeeded", 0), "failed": status.get("failed", 0) + status.get("timed_out", 0),
                   "running": status.get("running", 0) + status.get("queued", 0), "waiting_approval": status.get("waiting_approval", 0), "cancelled": status.get("cancelled", 0),
                   "avg_duration_ms": round(sum(done) / len(done), 1) if done else None, "tokens": sum(e.tokens_in + e.tokens_out for e in exs),
                   "cost_usd": round(sum(e.cost_usd for e in exs), 4), "estimated_usage_share": round(sum(1 for u in usage if u.estimated) / len(usage), 3) if usage else None},
        "status_breakdown": dict(status),
        "agent_usage": sorted([{"agent": agents.get(k, f"#{k}"), **v, "cost_usd": round(v["cost_usd"], 4)} for k, v in agent_use.items()], key=lambda x: -x["calls"]),
        "workflow_activity": [{"workflow": wf_names.get(k, f"#{k}"), "executions": v} for k, v in Counter(e.workflow_id for e in exs).most_common()],
        "tool_usage": [{"tool": k, **v, "success_rate": round(v["ok"] / v["calls"], 3) if v["calls"] else None} for k, v in tools.items()],
        "trend": [{"day": k, **v} for k, v in sorted(trend.items())],
        "recent_errors": [{"execution_id": e.id, "workflow": wf_names.get(e.workflow_id), "status": e.status, "error": e.error, "at": (e.finished_at or e.created_at).isoformat()}
                          for e in sorted([e for e in exs if e.error], key=lambda e: e.created_at, reverse=True)[:8]],
        "providers": provider_catalog(),
    }


@router.get("/usage")
def usage(days: int = Query(30, ge=1, le=365), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    since = utcnow() - timedelta(days=days)
    rows = list(db.scalars(select(UsageRecord).where(UsageRecord.workspace_id == ctx.ws_id, UsageRecord.created_at >= since)))
    agents = {a.id: a.name for a in db.scalars(select(Agent).where(Agent.workspace_id == ctx.ws_id))}
    by_model, by_day = defaultdict(lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}), defaultdict(lambda: {"tokens": 0, "cost_usd": 0.0})
    for r in rows:
        m = by_model[f"{r.provider}/{r.model}"]
        m["calls"] += 1
        m["tokens_in"] += r.tokens_in
        m["tokens_out"] += r.tokens_out
        m["cost_usd"] += r.cost_usd
        d = by_day[r.created_at.date().isoformat()]
        d["tokens"] += r.tokens_in + r.tokens_out
        d["cost_usd"] += r.cost_usd
    return {"days": days, "calls": len(rows), "tokens_in": sum(r.tokens_in for r in rows), "tokens_out": sum(r.tokens_out for r in rows), "cost_usd": round(sum(r.cost_usd for r in rows), 6),
            "estimated_calls": sum(1 for r in rows if r.estimated),
            "note": "Token counts are reported by the provider when available; demo-provider counts are estimates (≈4 chars per token) and cost $0. Prices: providers/base.py PRICING.",
            "by_model": [{"model": k, **v, "cost_usd": round(v["cost_usd"], 6)} for k, v in by_model.items()],
            "by_day": [{"day": k, **v, "cost_usd": round(v["cost_usd"], 6)} for k, v in sorted(by_day.items())],
            "by_agent": [{"agent": agents.get(a, f"#{a}"), "calls": c} for a, c in Counter(r.agent_id for r in rows).most_common()]}


# ---------------- admin ----------------
@router.get("/admin/overview")
def admin_overview(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    out = {}
    try:
        db.execute(text("SELECT 1"))
        out["database"] = {"status": "healthy", "engine": db.bind.dialect.name, "vector_search": "pgvector" if db.bind.dialect.name == "postgresql" else "python cosine (SQLite)"}
    except Exception as e:
        out["database"] = {"status": "down", "error": str(e)[:200]}
    out["redis"] = {"status": "healthy" if get_redis() is not None else ("not_configured" if not settings.redis_url else "down")}
    out["execution_mode"] = settings.execution_mode
    if settings.execution_mode == "celery":
        try:
            from ..worker import celery_app

            pong = celery_app.control.ping(timeout=1.5)
            out["workers"] = {"status": "healthy" if pong else "down", "count": len(pong)}
        except Exception as e:
            out["workers"] = {"status": "down", "error": type(e).__name__}
    wss = []
    for w in db.scalars(select(Workspace)):
        wss.append({"id": w.id, "name": w.name, "members": db.scalar(select(func.count(Membership.id)).where(Membership.workspace_id == w.id)),
                    "executions": db.scalar(select(func.count(Execution.id)).where(Execution.workspace_id == w.id)),
                    "tokens": db.scalar(select(func.sum(UsageRecord.tokens_in + UsageRecord.tokens_out)).where(UsageRecord.workspace_id == w.id)) or 0,
                    "cost_usd": round(db.scalar(select(func.sum(UsageRecord.cost_usd)).where(UsageRecord.workspace_id == w.id)) or 0, 4)})
    return {"services": out, "providers": provider_catalog(), "workspaces": wss, "users": db.scalar(select(func.count(User.id)))}


@router.get("/admin/users")
def admin_users(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [{"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active, "created_at": u.created_at.isoformat(),
             "workspaces": db.scalar(select(func.count(Membership.id)).where(Membership.user_id == u.id))} for u in db.scalars(select(User).order_by(User.id))]


class AdminUserIn(BaseModel):
    role: str | None = Field(default=None, pattern="^(admin|user)$")
    is_active: bool | None = None


@router.patch("/admin/users/{uid}")
def admin_update_user(uid: int, body: AdminUserIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = db.get(User, uid)
    if not u:
        raise HTTPException(404, "User not found")
    if u.id == admin.id:
        raise HTTPException(400, "You cannot change your own admin status")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(u, k, v)
    db.commit()
    audit(db, admin, "admin.user_update", f"user:{uid}", body.model_dump(exclude_none=True))
    return {"ok": True}


@router.get("/admin/audit-logs")
def audit_logs(admin: User = Depends(require_admin), db: Session = Depends(get_db), limit: int = Query(200, le=1000)):
    names = {u.id: u.email for u in db.scalars(select(User))}
    return [{"id": a.id, "workspace_id": a.workspace_id, "user": names.get(a.user_id), "action": a.action, "entity": a.entity, "details": a.details, "created_at": a.created_at.isoformat()}
            for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))]
