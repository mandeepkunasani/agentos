from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Agent, WorkflowVersion, Workflow
from ..providers import MODELS, provider_catalog
from ..security import Ctx, audit, get_ctx
from ..services.templates import AGENT_TEMPLATES
from ..tools.registry import TOOLS, workspace_enabled

router = APIRouter(tags=["agents"])


class AgentIn(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    description: str = Field("", max_length=2000)
    role: str = Field("assistant", min_length=2, max_length=64)
    system_prompt: str = Field("", max_length=20000)
    objectives: list[str] = []
    provider: str = "demo"
    model: str = "demo-local"
    temperature: float = Field(0.3, ge=0, le=2)
    max_tokens: int = Field(1024, ge=64, le=16000)
    tools: list[str] = []
    tool_config: dict = {}
    memory_config: dict = {"conversation": True, "workflow": True, "knowledge": False, "top_k": 3}
    max_steps: int = Field(6, ge=1, le=30)
    timeout_s: int = Field(120, ge=5, le=3600)
    input_schema: dict | None = None
    output_schema: dict | None = None

    @field_validator("role")
    @classmethod
    def _role(cls, v):
        return v.strip().lower().replace(" ", "_")


def out(a: Agent) -> dict:
    return {k: getattr(a, k) for k in ("id", "name", "description", "role", "system_prompt", "objectives", "provider", "model", "temperature", "max_tokens", "tools",
                                       "tool_config", "memory_config", "max_steps", "timeout_s", "input_schema", "output_schema", "template_key")} | {
        "updated_at": a.updated_at.isoformat() if a.updated_at else None, "is_demo_provider": a.provider == "demo"}


def _check(db: Session, ctx: Ctx, body: AgentIn):
    if body.provider not in MODELS:
        raise HTTPException(422, f"provider must be one of {list(MODELS)}")
    if body.model not in MODELS[body.provider]:
        raise HTTPException(422, f"model must be one of {MODELS[body.provider]} for {body.provider}")
    bad = [t for t in body.tools if t not in TOOLS]
    if bad:
        raise HTTPException(422, f"Unknown tools {bad}")
    disabled = [t for t in body.tools if t not in workspace_enabled(db, ctx.ws_id)]
    if disabled:
        raise HTTPException(422, f"Tools disabled in this workspace: {disabled}")
    if body.output_schema:
        import jsonschema

        try:
            jsonschema.Draft202012Validator.check_schema(body.output_schema)
        except jsonschema.SchemaError as e:
            raise HTTPException(422, f"Invalid output_schema: {e.message}")


def _get(db, ctx, aid) -> Agent:
    a = db.get(Agent, aid)
    if not a or a.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Agent not found")
    return a


@router.get("/providers")
def providers(ctx: Ctx = Depends(get_ctx)):
    return provider_catalog()


@router.get("/tools")
def tools(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    enabled = workspace_enabled(db, ctx.ws_id)
    return [{"name": k, "description": v["description"], "parameters": v["parameters"], "enabled": k in enabled} for k, v in TOOLS.items()]


@router.get("/agents/templates")
def templates(ctx: Ctx = Depends(get_ctx)):
    return AGENT_TEMPLATES


@router.get("/agents")
def list_agents(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return [out(a) for a in db.scalars(select(Agent).where(Agent.workspace_id == ctx.ws_id).order_by(Agent.id))]


@router.post("/agents", status_code=201)
def create(body: AgentIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    _check(db, ctx, body)
    a = Agent(workspace_id=ctx.ws_id, created_by=ctx.user.id, **body.model_dump())
    db.add(a)
    db.commit()
    audit(db, ctx, "agent.create", f"agent:{a.id}", {"name": a.name, "provider": a.provider})
    return out(a)


@router.post("/agents/from-template/{key}", status_code=201)
def from_template(key: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    t = AGENT_TEMPLATES.get(key)
    if not t:
        raise HTTPException(404, "Unknown template")
    enabled = workspace_enabled(db, ctx.ws_id)
    a = Agent(workspace_id=ctx.ws_id, created_by=ctx.user.id, template_key=key, provider="demo", model="demo-local",
              **{k: ([x for x in v if x in enabled] if k == "tools" else v) for k, v in t.items()})
    db.add(a)
    db.commit()
    audit(db, ctx, "agent.create", f"agent:{a.id}", {"template": key})
    return out(a)


@router.get("/agents/{aid}")
def get(aid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    a = _get(db, ctx, aid)
    used = [w.name for w in db.scalars(select(Workflow).where(Workflow.workspace_id == ctx.ws_id))
            if any((n.get("data") or {}).get("agent_id") == aid for v in db.scalars(select(WorkflowVersion).where(WorkflowVersion.workflow_id == w.id, WorkflowVersion.version == w.current_version)) for n in v.graph["nodes"])]
    return {**out(a), "used_in_workflows": used}


@router.put("/agents/{aid}")
def update(aid: int, body: AgentIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    a = _get(db, ctx, aid)
    _check(db, ctx, body)
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    db.commit()
    audit(db, ctx, "agent.update", f"agent:{a.id}")
    return out(a)


@router.post("/agents/{aid}/duplicate", status_code=201)
def duplicate(aid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    a = _get(db, ctx, aid)
    data = {k: v for k, v in out(a).items() if k in AgentIn.model_fields}
    data["name"] = f"{a.name} (copy)"
    c = Agent(workspace_id=ctx.ws_id, created_by=ctx.user.id, template_key=a.template_key, **data)
    db.add(c)
    db.commit()
    return out(c)


@router.delete("/agents/{aid}", status_code=204)
def delete(aid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    a = _get(db, ctx, aid)
    if get(aid, ctx, db)["used_in_workflows"]:
        raise HTTPException(409, "Agent is used by a workflow's current version; remove it from the workflow first")
    db.delete(a)
    db.commit()
    audit(db, ctx, "agent.delete", f"agent:{aid}")
