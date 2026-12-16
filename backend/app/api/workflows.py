import jsonschema
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..engine.graph import validate_graph
from ..models import Agent, Approval, Execution, ExecutionEvent, HumanRating, Message, UsageRecord, Workflow, WorkflowVersion, utcnow
from ..security import Ctx, audit, get_ctx
from ..services.dispatch import enqueue

router = APIRouter(tags=["workflows & executions"])
TERMINAL = ("succeeded", "failed", "cancelled", "timed_out")


class WorkflowIn(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    description: str = ""
    graph: dict
    input_schema: dict | None = None
    output_schema: dict | None = None
    settings: dict = {"timeout_s": 900, "max_steps": 60, "retries": 1}


class ExecuteIn(BaseModel):
    input: dict = {}


def _agent_ids(db, ws_id) -> set[int]:
    return set(db.scalars(select(Agent.id).where(Agent.workspace_id == ws_id)))


def _validate(db, ctx, body: WorkflowIn) -> list[str]:
    errs = validate_graph(body.graph, _agent_ids(db, ctx.ws_id))
    for name, sch in (("input_schema", body.input_schema), ("output_schema", body.output_schema)):
        if sch:
            try:
                jsonschema.Draft202012Validator.check_schema(sch)
            except jsonschema.SchemaError as e:
                errs.append(f"{name}: {e.message}")
    s = body.settings or {}
    if not (10 <= int(s.get("timeout_s", 900)) <= 86400) or not (5 <= int(s.get("max_steps", 60)) <= 500) or not (0 <= int(s.get("retries", 1)) <= 5):
        errs.append("settings out of range (timeout_s 10–86400, max_steps 5–500, retries 0–5)")
    return errs


def wf_out(db, w: Workflow, with_graph=True) -> dict:
    v = db.scalar(select(WorkflowVersion).where(WorkflowVersion.workflow_id == w.id, WorkflowVersion.version == w.current_version))
    runs = db.scalar(select(func.count(Execution.id)).where(Execution.workflow_id == w.id)) or 0
    last = db.scalar(select(Execution).where(Execution.workflow_id == w.id).order_by(Execution.created_at.desc()))
    d = {"id": w.id, "name": w.name, "description": w.description, "version": w.current_version, "is_demo": w.is_demo, "runs": runs,
         "last_status": last.status if last else None, "updated_at": w.updated_at.isoformat() if w.updated_at else None,
         "node_count": len(v.graph["nodes"]) if v else 0}
    if with_graph and v:
        d.update({"graph": v.graph, "input_schema": v.input_schema, "output_schema": v.output_schema, "settings": v.settings})
    return d


def _wf(db, ctx, wid) -> Workflow:
    w = db.get(Workflow, wid)
    if not w or w.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Workflow not found")
    return w


@router.get("/workflows")
def list_wf(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return [wf_out(db, w, with_graph=False) for w in db.scalars(select(Workflow).where(Workflow.workspace_id == ctx.ws_id).order_by(Workflow.id))]


@router.post("/workflows/validate")
def validate(body: WorkflowIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    errs = _validate(db, ctx, body)
    return {"valid": not errs, "errors": errs}


@router.post("/workflows", status_code=201)
def create_wf(body: WorkflowIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    errs = _validate(db, ctx, body)
    if errs:
        raise HTTPException(422, {"message": "Workflow is invalid", "errors": errs})
    w = Workflow(workspace_id=ctx.ws_id, name=body.name, description=body.description, created_by=ctx.user.id)
    db.add(w)
    db.flush()
    db.add(WorkflowVersion(workflow_id=w.id, version=1, graph=body.graph, input_schema=body.input_schema, output_schema=body.output_schema, settings=body.settings, created_by=ctx.user.id))
    db.commit()
    audit(db, ctx, "workflow.create", f"workflow:{w.id}")
    return wf_out(db, w)


@router.get("/workflows/{wid}")
def get_wf(wid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    w = _wf(db, ctx, wid)
    versions = [{"version": v.version, "created_at": v.created_at.isoformat(), "nodes": len(v.graph["nodes"])} for v in db.scalars(select(WorkflowVersion).where(WorkflowVersion.workflow_id == w.id).order_by(WorkflowVersion.version.desc()))]
    return {**wf_out(db, w), "versions": versions}


@router.put("/workflows/{wid}")
def update_wf(wid: int, body: WorkflowIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Saving creates a new immutable version; running executions keep their version."""
    ctx.require_owner()
    w = _wf(db, ctx, wid)
    errs = _validate(db, ctx, body)
    if errs:
        raise HTTPException(422, {"message": "Workflow is invalid", "errors": errs})
    w.current_version += 1
    w.name, w.description, w.updated_at = body.name, body.description, utcnow()
    db.add(WorkflowVersion(workflow_id=w.id, version=w.current_version, graph=body.graph, input_schema=body.input_schema, output_schema=body.output_schema, settings=body.settings, created_by=ctx.user.id))
    db.commit()
    audit(db, ctx, "workflow.update", f"workflow:{w.id}", {"version": w.current_version})
    return wf_out(db, w)


@router.post("/workflows/{wid}/duplicate", status_code=201)
def duplicate_wf(wid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    src = get_wf(wid, ctx, db)
    return create_wf(WorkflowIn(name=f"{src['name']} (copy)", description=src["description"], graph=src["graph"], input_schema=src["input_schema"],
                                output_schema=src["output_schema"], settings=src["settings"]), ctx, db)


@router.delete("/workflows/{wid}", status_code=204)
def delete_wf(wid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    w = _wf(db, ctx, wid)
    if db.scalar(select(Execution.id).where(Execution.workflow_id == w.id, Execution.status.in_(["queued", "running", "waiting_approval"]))):
        raise HTTPException(409, "Workflow has active executions")
    db.delete(w)
    db.commit()
    audit(db, ctx, "workflow.delete", f"workflow:{wid}")


@router.post("/workflows/{wid}/execute", status_code=202)
def execute(wid: int, body: ExecuteIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db), idempotency_key: str | None = Header(default=None)):
    w = _wf(db, ctx, wid)
    if idempotency_key:
        prev = db.scalar(select(Execution).where(Execution.workflow_id == w.id, Execution.idempotency_key == idempotency_key, Execution.created_by == ctx.user.id))
        if prev:
            return {**ex_out(prev), "idempotent_replay": True}
    v = db.scalar(select(WorkflowVersion).where(WorkflowVersion.workflow_id == w.id, WorkflowVersion.version == w.current_version))
    if v.input_schema:
        errs = [f"{'/'.join(map(str, e.path)) or 'input'}: {e.message}" for e in jsonschema.Draft202012Validator(v.input_schema).iter_errors(body.input)]
        if errs:
            raise HTTPException(422, {"message": "Input does not match the workflow's input schema", "errors": errs})
    ex = Execution(workspace_id=ctx.ws_id, workflow_id=w.id, workflow_version=v.version, input=body.input, created_by=ctx.user.id, idempotency_key=idempotency_key)
    db.add(ex)
    db.commit()
    audit(db, ctx, "execution.start", f"execution:{ex.id}", {"workflow": w.name})
    enqueue(ex.id)
    db.refresh(ex)
    return ex_out(ex)


# ---------------- executions ----------------
def ex_out(e: Execution, wf_name: str | None = None) -> dict:
    return {"id": e.id, "workflow_id": e.workflow_id, "workflow": wf_name, "workflow_version": e.workflow_version, "status": e.status, "input": e.input, "output": e.output,
            "current_node": e.current_node, "current_agent_id": e.current_agent_id, "error": e.error, "attempts": e.attempts, "tokens_in": e.tokens_in, "tokens_out": e.tokens_out,
            "cost_usd": e.cost_usd, "is_evaluation": e.is_evaluation, "created_by": e.created_by, "created_at": e.created_at.isoformat(),
            "started_at": e.started_at.isoformat() if e.started_at else None, "finished_at": e.finished_at.isoformat() if e.finished_at else None, "duration_ms": e.duration_ms}


def _ex(db, ctx, eid) -> Execution:
    e = db.get(Execution, eid)
    if not e or e.workspace_id != ctx.ws_id or (not ctx.is_owner and e.created_by != ctx.user.id):
        raise HTTPException(404, "Execution not found")
    return e


@router.get("/executions")
def list_ex(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db), workflow_id: int | None = None, status: str | None = None,
            include_evaluations: bool = False, limit: int = Query(100, le=500)):
    q = select(Execution).where(Execution.workspace_id == ctx.ws_id)
    if not ctx.is_owner:
        q = q.where(Execution.created_by == ctx.user.id)  # members see their own runs
    if workflow_id:
        q = q.where(Execution.workflow_id == workflow_id)
    if status:
        q = q.where(Execution.status.in_(status.split(",")))
    if not include_evaluations:
        q = q.where(Execution.is_evaluation.is_(False))
    names = {w.id: w.name for w in db.scalars(select(Workflow).where(Workflow.workspace_id == ctx.ws_id))}
    return [ex_out(e, names.get(e.workflow_id)) for e in db.scalars(q.order_by(Execution.created_at.desc()).limit(limit))]


@router.get("/executions/{eid}")
def get_ex(eid: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    e = _ex(db, ctx, eid)
    w = db.get(Workflow, e.workflow_id)
    v = db.scalar(select(WorkflowVersion).where(WorkflowVersion.workflow_id == w.id, WorkflowVersion.version == e.workflow_version))
    events = [{"seq": x.seq, "type": x.type, "node_id": x.node_id, "agent_id": x.agent_id, "payload": x.payload, "created_at": x.created_at.isoformat()}
              for x in db.scalars(select(ExecutionEvent).where(ExecutionEvent.execution_id == eid).order_by(ExecutionEvent.seq))]
    msgs = [{"id": m.id, "node_id": m.node_id, "agent_id": m.agent_id, "role": m.role, "content": m.content, "tokens": m.tokens, "created_at": m.created_at.isoformat()}
            for m in db.scalars(select(Message).where(Message.execution_id == eid).order_by(Message.id))]
    approvals = [ap_out(a) for a in db.scalars(select(Approval).where(Approval.execution_id == eid).order_by(Approval.id))]
    usage = db.execute(select(UsageRecord.agent_id, UsageRecord.provider, UsageRecord.model, func.sum(UsageRecord.tokens_in), func.sum(UsageRecord.tokens_out), func.sum(UsageRecord.cost_usd), func.count(UsageRecord.id), func.min(UsageRecord.estimated.cast(Integer)))
                       .where(UsageRecord.execution_id == eid).group_by(UsageRecord.agent_id, UsageRecord.provider, UsageRecord.model)).all()
    agents = {a.id: a.name for a in db.scalars(select(Agent).where(Agent.workspace_id == ctx.ws_id))}
    ratings = [{"rating": r.rating, "comment": r.comment, "user_id": r.user_id} for r in db.scalars(select(HumanRating).where(HumanRating.execution_id == eid))]
    return {**ex_out(e, w.name), "graph": v.graph if v else None, "events": events, "messages": msgs, "approvals": approvals, "ratings": ratings,
            "usage": [{"agent": agents.get(u[0]), "provider": u[1], "model": u[2], "tokens_in": u[3], "tokens_out": u[4], "cost_usd": round(u[5] or 0, 6), "calls": u[6], "estimated": bool(u[7])} for u in usage]}


@router.post("/executions/{eid}/cancel")
def cancel(eid: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    e = _ex(db, ctx, eid)
    if e.status in TERMINAL:
        raise HTTPException(409, f"Execution already {e.status}")
    if e.status in ("queued", "waiting_approval"):
        e.status, e.error, e.finished_at = "cancelled", "Cancelled by user", utcnow()
        for ap in db.scalars(select(Approval).where(Approval.execution_id == eid, Approval.status == "pending")):
            ap.status = "rejected"
    else:
        e.status = "cancelling"  # the engine stops at the next checkpoint
    db.commit()
    audit(db, ctx, "execution.cancel", f"execution:{eid}")
    from ..events import publish_event

    publish_event({"execution_id": eid, "workspace_id": e.workspace_id, "type": "execution_" + e.status, "status": e.status, "payload": {}, "seq": 0})
    return ex_out(e)


@router.post("/executions/{eid}/retry", status_code=202)
def retry(eid: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Resume a failed or timed-out execution; completed nodes are replayed from their checkpoints."""
    e = _ex(db, ctx, eid)
    if e.status not in ("failed", "timed_out", "running"):
        raise HTTPException(409, "Only failed, timed-out or stuck executions can be retried")
    e.status, e.error, e.finished_at, e.started_at = "queued", None, None, utcnow()
    db.commit()
    audit(db, ctx, "execution.retry", f"execution:{eid}")
    enqueue(e.id)
    return ex_out(e)


class RatingIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/executions/{eid}/rating")
def rate(eid: str, body: RatingIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _ex(db, ctx, eid)
    r = db.scalar(select(HumanRating).where(HumanRating.execution_id == eid, HumanRating.user_id == ctx.user.id))
    if r:
        r.rating, r.comment = body.rating, body.comment
    else:
        db.add(HumanRating(execution_id=eid, user_id=ctx.user.id, rating=body.rating, comment=body.comment))
    db.commit()
    return {"ok": True}


# ---------------- approvals (human-in-the-loop) ----------------
def ap_out(a: Approval) -> dict:
    return {"id": a.id, "execution_id": a.execution_id, "node_key": a.node_key, "title": a.title, "proposed": a.proposed, "status": a.status,
            "instructions": a.instructions, "decided_by": a.decided_by, "decided_at": a.decided_at.isoformat() if a.decided_at else None, "created_at": a.created_at.isoformat()}


@router.get("/approvals")
def approvals(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db), status: str = "pending"):
    q = select(Approval).where(Approval.workspace_id == ctx.ws_id, Approval.status == status)
    rows = list(db.scalars(q.order_by(Approval.created_at.desc())))
    if not ctx.is_owner:
        mine = set(db.scalars(select(Execution.id).where(Execution.created_by == ctx.user.id)))
        rows = [r for r in rows if r.execution_id in mine]
    return [ap_out(a) for a in rows]


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    instructions: str | None = Field(default=None, max_length=5000)


@router.post("/approvals/{aid}/decide")
def decide(aid: int, body: DecisionIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    a = db.get(Approval, aid)
    if not a or a.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Approval not found")
    e = _ex(db, ctx, a.execution_id)
    if a.status != "pending":
        raise HTTPException(409, f"Already {a.status}")
    a.status = "approved" if body.decision == "approve" else "rejected"
    a.instructions, a.decided_by, a.decided_at = body.instructions, ctx.user.id, utcnow()
    e.status = "queued"
    db.commit()
    audit(db, ctx, f"approval.{a.status}", f"execution:{e.id}", {"approval": a.id, "instructions": body.instructions})
    enqueue(e.id)  # resume: approved -> continue; rejected -> execution ends as failed with the reason
    return ap_out(a)
