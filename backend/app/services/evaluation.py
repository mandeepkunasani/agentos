"""Evaluation centre: run test cases through a workflow and score the results.

Per case: task completion, expected-vs-actual similarity (sequence ratio + token F1), required
phrases, structured-output validation, duration, tool success rate, reviewer-agent score and (later)
human ratings. Runs are stored and can be compared.
"""
import difflib
import json
import re
from statistics import mean

import jsonschema
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..engine.runner import parse_json, run_execution
from ..models import Agent, Approval, Evaluation, EvaluationRun, Execution, ExecutionEvent, HumanRating, UsageRecord, Workflow, utcnow
from ..providers import get_provider
from ..providers.demo import BANNER

TOKEN = re.compile(r"[a-z0-9]+")


def _clean(t: str) -> str:
    return (t or "").replace(BANNER, "").strip()


def token_f1(a: str, b: str) -> float:
    ta, tb = TOKEN.findall(a.lower()), TOKEN.findall(b.lower())
    if not ta or not tb:
        return 0.0
    common = sum(min(ta.count(w), tb.count(w)) for w in set(ta))
    if not common:
        return 0.0
    p, r = common / len(tb), common / len(ta)
    return round(2 * p * r / (p + r), 4)


def similarity(expected: str, actual: str) -> float:
    if not expected:
        return None
    seq = difflib.SequenceMatcher(None, expected.lower(), actual.lower()[: len(expected) * 4]).ratio()
    return round(0.5 * seq + 0.5 * token_f1(expected, actual), 4)


def reviewer_score(db: Session, agent: Agent, case: dict, actual: str, execution_id: str) -> dict | None:
    prov = get_provider(agent.provider)
    msgs = [{"role": "system", "content": f"{agent.system_prompt}\nRole: reviewer"},
            {"role": "user", "content": f"Task input: {json.dumps(case.get('input'))}\nExpected (reference): {case.get('expected', '')}\n\nActual output:\n{actual[:6000]}\n\n"
                                        'Return JSON: {"approved": bool, "score": 0-10, "feedback": "..."}'}]
    try:
        res = prov.chat(msgs, [], agent.model, 0.0, 400, json_mode=True)
    except Exception as e:
        return {"error": str(e)[:200]}
    db.add(UsageRecord(workspace_id=agent.workspace_id, execution_id=execution_id, agent_id=agent.id, provider=res.provider, model=res.model,
                       tokens_in=res.tokens_in, tokens_out=res.tokens_out, cost_usd=res.cost_usd, estimated=not res.usage_reported))
    db.commit()
    j = parse_json(res.content) or {}
    return {"score": j.get("score"), "approved": j.get("approved"), "feedback": j.get("feedback"), "provider": res.provider}


def score_case(db: Session, ev: Evaluation, case: dict, ex: Execution) -> dict:
    out = ex.output or {}
    text = _clean(out.get("text", ""))
    events = list(db.scalars(select(ExecutionEvent).where(ExecutionEvent.execution_id == ex.id, ExecutionEvent.type == "tool_result")))
    tools_ok = sum(1 for e in events if e.payload.get("ok"))
    must = case.get("must_contain") or []
    schema_ok = None
    if case.get("output_schema"):
        data = out.get("json") if out.get("json") is not None else parse_json(text)
        schema_ok = data is not None and not list(jsonschema.Draft202012Validator(case["output_schema"]).iter_errors(data))
    r = {
        "execution_id": ex.id, "input": case.get("input"), "status": ex.status, "completed": ex.status == "succeeded",
        "similarity": similarity(case.get("expected", ""), text) if case.get("expected") else None,
        "contains_rate": round(sum(1 for m in must if m.lower() in text.lower()) / len(must), 4) if must else None,
        "missing_phrases": [m for m in must if m.lower() not in text.lower()],
        "schema_valid": schema_ok, "duration_ms": ex.duration_ms, "tool_calls": len(events), "tool_success_rate": round(tools_ok / len(events), 4) if events else None,
        "tokens": ex.tokens_in + ex.tokens_out, "cost_usd": ex.cost_usd, "error": ex.error, "output_preview": text[:600],
    }
    if ev.reviewer_agent_id and ex.status == "succeeded":
        ag = db.get(Agent, ev.reviewer_agent_id)
        if ag:
            r["reviewer"] = reviewer_score(db, ag, case, text, ex.id)
    return r


def aggregate(results: list[dict], db: Session | None = None) -> dict:
    def avg(key, sub=None):
        vals = [(r.get(key) or {}).get(sub) if sub else r.get(key) for r in results]
        vals = [float(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return round(mean(vals), 4) if vals else None

    schema = [r["schema_valid"] for r in results if r.get("schema_valid") is not None]
    ratings = []
    if db is not None:
        ids = [r["execution_id"] for r in results]
        ratings = [h.rating for h in db.scalars(select(HumanRating).where(HumanRating.execution_id.in_(ids)))] if ids else []
    return {"cases": len(results), "completion_rate": round(sum(r["completed"] for r in results) / len(results), 4) if results else None,
            "avg_similarity": avg("similarity"), "avg_contains_rate": avg("contains_rate"), "schema_valid_rate": round(sum(schema) / len(schema), 4) if schema else None,
            "avg_duration_ms": avg("duration_ms"), "tool_success_rate": avg("tool_success_rate"), "avg_reviewer_score": avg("reviewer", "score"),
            "avg_human_rating": round(mean(ratings), 2) if ratings else None, "human_ratings": len(ratings),
            "total_cost_usd": round(sum(r.get("cost_usd") or 0 for r in results), 6), "total_tokens": sum(r.get("tokens") or 0 for r in results)}


def execute_evaluation_run(run_id: int, auto_approve: bool = True):
    db = SessionLocal()
    try:
        run = db.get(EvaluationRun, run_id)
        ev = db.get(Evaluation, run.evaluation_id)
        wf = db.get(Workflow, ev.workflow_id)
        results = []
        for case in ev.cases:
            ex = Execution(workspace_id=ev.workspace_id, workflow_id=wf.id, workflow_version=run.workflow_version, input=case.get("input") or {}, is_evaluation=True, created_by=run.created_by)
            db.add(ex)
            db.commit()
            run_execution(ex.id)
            for _ in range(5):  # evaluations auto-approve human checkpoints so cases can finish unattended
                db.refresh(ex)
                if ex.status != "waiting_approval" or not auto_approve:
                    break
                for ap in db.scalars(select(Approval).where(Approval.execution_id == ex.id, Approval.status == "pending")):
                    ap.status, ap.instructions, ap.decided_at = "approved", "auto-approved by evaluation run", utcnow()
                db.commit()
                run_execution(ex.id)
            db.refresh(ex)
            results.append(score_case(db, ev, case, ex))
            run.results = list(results)
            db.commit()
        run.metrics = aggregate(results, db)
        run.status, run.finished_at = "completed", utcnow()
        db.commit()
    except Exception as e:
        db.rollback()
        run = db.get(EvaluationRun, run_id)
        run.status = "failed"
        run.metrics = {**(run.metrics or {}), "error": str(e)[:500]}
        run.finished_at = utcnow()
        db.commit()
    finally:
        db.close()
