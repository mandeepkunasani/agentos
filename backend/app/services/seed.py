"""Demo data: users, a workspace, template agents, knowledge documents, three collaborating
workflows, an evaluation suite and a few real executions (run with the local demo provider)."""
import logging
import os

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Agent, Document, Evaluation, Execution, Membership, User, Workflow, WorkflowVersion, Workspace
from ..security import hash_password
from . import knowledge
from .templates import AGENT_TEMPLATES, sample_workflows

log = logging.getLogger("agentos.seed")
USERS = [("admin@agentos.local", "Alex Admin", "admin", "Admin@12345", "owner"),
         ("owner@agentos.local", "Olivia Owner", "user", "Owner@12345", "owner"),
         ("member@agentos.local", "Max Member", "user", "Member@12345", "member")]

HANDBOOK = """# Northwind Gadgets — Product & Market Handbook (synthetic demo document)

## Company overview
Northwind Gadgets is a fictional consumer-electronics retailer used for AgentOS demos. It sells smart-home devices, wearables and audio products online and through 40 partner stores.

## Product lines
Smart-home devices are the fastest-growing line, with demand driven by energy-saving thermostats and video doorbells. Wearables include fitness bands and smartwatches; customers value battery life above screen size. Audio products (earbuds and speakers) have the highest return rate, mostly due to fit issues with earbuds.

## Customers
Most customers are 25 to 44 years old. Repeat buyers account for a large share of revenue and respond well to bundle offers. Support tickets peak in January after holiday sales.

## Market notes
Competitors compete heavily on price for audio products, while smart-home buyers prioritise reliability and app quality. Sustainability claims (recyclable packaging, repairability) increasingly influence purchase decisions.

## Policies
Returns are accepted within 30 days. Data about customers is processed under the company privacy policy and never sold.
"""

SALES_CSV = "month,category,region,units,revenue\n" + "\n".join(
    f"2026-{m:02d},{c},{r},{u},{u * p}" for m in range(1, 7) for (c, p) in (("smart_home", 120), ("wearables", 90), ("audio", 60)) for r, u in (("north", 100 + m * 7 + len(c)), ("south", 80 + m * 5 + len(c) * 2))
)


def seed(db: Session, run_executions: bool = True):
    if db.scalar(select(func.count(User.id))):
        return
    ws = Workspace(name="Demo Workspace", settings={"enabled_tools": None})
    ws.settings = {}
    db.add(ws)
    db.flush()
    for email, name, role, pw, ws_role in USERS:
        u = User(email=email, full_name=name, role=role, hashed_password=hash_password(pw))
        db.add(u)
        db.flush()
        db.add(Membership(user_id=u.id, workspace_id=ws.id, role=ws_role))
    ws.created_by = 1
    db.commit()
    owner = db.scalar(select(User).where(User.email == "owner@agentos.local"))

    for kind, (fname, body) in {"md": ("northwind_handbook.md", HANDBOOK), "csv": ("northwind_sales.csv", SALES_CSV)}.items():
        k, text, raw = knowledge.extract(fname, body.encode())
        d = Document(workspace_id=ws.id, filename=fname, content_type="text/markdown" if kind == "md" else "text/csv", kind=k, size_bytes=len(body), text=text, raw=raw, is_dataset=k == "csv", uploaded_by=owner.id)
        db.add(d)
        db.commit()
        knowledge.index_document(db, d)

    ids = {}
    for key, t in AGENT_TEMPLATES.items():
        a = Agent(workspace_id=ws.id, template_key=key, provider="demo", model="demo-local", created_by=owner.id, max_steps=6, timeout_s=120,
                  **{k: v for k, v in t.items() if k in ("name", "role", "description", "system_prompt", "objectives", "tools", "memory_config", "output_schema")})
        db.add(a)
        db.flush()
        ids[key] = a.id
    db.commit()

    wfs = []
    for spec in sample_workflows(ids):
        wf = Workflow(workspace_id=ws.id, name=spec["name"], description=spec["description"], is_demo=True, created_by=owner.id)
        db.add(wf)
        db.flush()
        db.add(WorkflowVersion(workflow_id=wf.id, version=1, graph=spec["graph"], input_schema=spec["input_schema"], settings=spec["settings"], created_by=owner.id))
        wfs.append(wf)
    db.commit()

    db.add(Evaluation(workspace_id=ws.id, name="Market brief quality", workflow_id=wfs[1].id, reviewer_agent_id=ids["reviewer"], created_by=owner.id, cases=[
        {"input": {"topic": "smart home devices", "audience": "executives"}, "expected": "Smart-home devices are the fastest-growing line, driven by thermostats and video doorbells.", "must_contain": ["smart", "summary"]},
        {"input": {"topic": "audio product returns", "audience": "product team"}, "expected": "Audio products have the highest return rate, mostly due to earbud fit issues.", "must_contain": ["audio", "return"]},
        {"input": {"topic": "wearables battery life", "audience": "marketing"}, "expected": "Wearable customers value battery life above screen size.", "must_contain": ["battery"]},
    ]))
    db.commit()

    if run_executions and os.getenv("SEED_EXECUTIONS", "true").lower() == "true":
        from ..engine.runner import run_execution

        for wf, inp in ((wfs[1], {"topic": "smart home devices", "audience": "executives"}), (wfs[2], {"topic": "which product category grows fastest?"}),
                        (wfs[0], {"topic": "earbud returns", "audience": "support leads"})):
            ex = Execution(workspace_id=ws.id, workflow_id=wf.id, workflow_version=1, input=inp, created_by=owner.id)
            db.add(ex)
            db.commit()
            run_execution(ex.id)  # the third one stops at the human approval step on purpose
    log.info("seed complete")
