"""LangGraph execution engine.

A workflow version's graph is compiled into a LangGraph `StateGraph`:
  * agent / approval / condition / supervisor / start / end nodes become graph nodes
  * several outgoing edges from a node run in parallel (LangGraph supersteps)
  * nodes flagged `wait_for_all` join their incoming branches (`add_edge([a, b], c)`)
  * condition and supervisor nodes use conditional edges (routing, supervisor-worker loops)

Durability and human-in-the-loop use deterministic replay: every completed node result is cached in
`executions.state.cache` under `node_id#visit`. When an execution pauses for approval, is retried after
a failure, or is resumed after a worker crash, the graph is re-run from the start; cached nodes return
their stored result instantly (no LLM call, no tool call), so execution continues exactly where it
stopped. Because routing only depends on cached outputs, the replay follows the same path.
"""
import json
import logging
import re
import threading
import time
from datetime import timedelta
from operator import add
from typing import Annotated, Any, TypedDict

import jsonschema
from langgraph.graph import END, START, StateGraph
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..events import publish_event
from ..metrics import EXECUTIONS, LLM_TOKENS, NODE_LATENCY
from ..models import Agent, Approval, Execution, ExecutionEvent, Message, UsageRecord, Workflow, WorkflowVersion, utcnow
from ..providers import ProviderError, get_provider
from ..services import knowledge
from ..tools.registry import ToolContext, run_tool, specs_for
from .graph import outgoing

log = logging.getLogger("agentos.engine")


class Paused(Exception):
    pass


class Cancelled(Exception):
    pass


class TimedOut(Exception):
    pass


class Rejected(Exception):
    pass


class NodeFailed(Exception):
    def __init__(self, msg: str, retryable: bool = False):
        super().__init__(msg)
        self.retryable = retryable


def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def _last(a, b):
    return b if b is not None else a


class State(TypedDict, total=False):
    input: dict
    outputs: Annotated[dict, _merge]
    route: Annotated[dict, _merge]
    last: Annotated[Any, _last]
    trail: Annotated[list, add]
    instructions: Annotated[list, add]


def parse_json(text: str):
    if not text:
        return None
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", t, re.S)
    if m:
        t = m.group(1)
    else:
        start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=-1)
        if start < 0:
            return None
        t = t[start:]
    for end in range(len(t), 0, -1):
        if t[end - 1] in "}]":
            try:
                return json.loads(t[:end])
            except json.JSONDecodeError:
                continue
    return None


def render(template: str, state: dict) -> str:
    """Fill {field} placeholders from the workflow input and {outputs.node_id} from earlier nodes."""
    inp = state.get("input") or {}
    outs = state.get("outputs") or {}

    def rep(m):
        key = m.group(1)
        if key.startswith("outputs."):
            return str((outs.get(key.split(".", 1)[1]) or {}).get("text", ""))[:3000]
        v = get_path(inp, key)
        return m.group(0) if v is None else (v if isinstance(v, str) else json.dumps(v))
    return re.sub(r"\{([A-Za-z0-9_.]+)\}", rep, template or "")


def get_path(obj, path: str | None):
    if not path:
        return obj
    cur = obj
    for p in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(p)
        elif isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        else:
            return None
    return cur


def eval_rule(rule: dict, state: dict) -> bool:
    src = rule.get("source") or "last"
    out = state.get("last") if src == "last" else (state.get("outputs") or {}).get(src, {})
    if isinstance(out, dict) and "text" in out:
        data = out.get("json") if out.get("json") is not None else out.get("text")
    else:
        data = out
    if isinstance(data, str) and rule.get("field"):
        data = parse_json(data)
    val = get_path(data, rule.get("field")) if rule.get("field") else data
    op, target = rule.get("op"), rule.get("value")
    try:
        if op == "exists":
            return val is not None
        if op == "not_exists":
            return val is None
        if op == "eq":
            return val == target or str(val).lower() == str(target).lower()
        if op == "ne":
            return not (val == target or str(val).lower() == str(target).lower())
        if op == "contains":
            return str(target).lower() in (json.dumps(val) if not isinstance(val, str) else val).lower()
        if op == "not_contains":
            return str(target).lower() not in (json.dumps(val) if not isinstance(val, str) else val).lower()
        if op == "gt":
            return float(val) > float(target)
        if op == "lt":
            return float(val) < float(target)
    except (TypeError, ValueError):
        return False
    return False


class Runner:
    def __init__(self, execution_id: str, sleep=time.sleep):
        self.db: Session = SessionLocal()
        self.lock = threading.RLock()
        self.sleep = sleep
        self.ex = self.db.get(Execution, execution_id)
        self.wf = self.db.get(Workflow, self.ex.workflow_id)
        self.ver = self.db.scalar(select(WorkflowVersion).where(WorkflowVersion.workflow_id == self.wf.id, WorkflowVersion.version == self.ex.workflow_version))
        self.graph = self.ver.graph
        self.nodes = {n["id"]: n for n in self.graph["nodes"]}
        self.out = outgoing(self.graph)
        self.agents = {a.id: a for a in self.db.scalars(select(Agent).where(Agent.workspace_id == self.ex.workspace_id))}
        self.cache: dict = dict((self.ex.state or {}).get("cache", {}))
        self.visits: dict[str, int] = {}
        self.final = None
        self.deadline: float | None = None
        settings = self.ver.settings or {}
        self.timeout_s = int(settings.get("timeout_s", 900))
        self.max_steps = int(settings.get("max_steps", 60))
        self.retries = int(settings.get("retries", 1))
        self.seq = self.db.scalar(select(func.max(ExecutionEvent.seq)).where(ExecutionEvent.execution_id == execution_id)) or 0

    # ---------- infrastructure ----------
    def emit(self, type_: str, node_id: str | None = None, agent_id: int | None = None, **payload):
        with self.lock:
            self.seq += 1
            ev = ExecutionEvent(execution_id=self.ex.id, seq=self.seq, type=type_, node_id=node_id, agent_id=agent_id, payload=payload)
            self.db.add(ev)
            self.db.commit()
            event = {"execution_id": self.ex.id, "workspace_id": self.ex.workspace_id, "seq": self.seq, "type": type_, "node_id": node_id, "agent_id": agent_id,
                     "payload": payload, "status": self.ex.status, "created_at": ev.created_at.isoformat()}
        publish_event(event, from_worker=False)

    def check(self):
        with self.lock:
            st = self.db.scalar(select(Execution.status).where(Execution.id == self.ex.id).execution_options(populate_existing=True))
        if st in ("cancelling", "cancelled"):
            raise Cancelled()
        if self.deadline and time.time() > self.deadline:
            raise TimedOut()

    def save_cache(self, key: str, update: dict):
        with self.lock:
            self.cache[key] = update
            self.ex.state = {**(self.ex.state or {}), "cache": dict(self.cache)}
            self.db.commit()

    def visit(self, nid: str) -> int:
        with self.lock:
            self.visits[nid] = self.visits.get(nid, 0) + 1
            return self.visits[nid]

    def label(self, nid: str) -> str:
        n = self.nodes[nid]
        return (n.get("data") or {}).get("label") or (self.agents.get(int((n.get("data") or {}).get("agent_id") or 0)).name if (n.get("data") or {}).get("agent_id") and int(n["data"]["agent_id"]) in self.agents else nid)

    # ---------- LLM agent loop ----------
    def call_agent(self, nid: str, agent: Agent, state: dict, instruction: str, extra: str = "", visit: int = 1) -> dict:
        prov = get_provider(agent.provider)
        tctx = ToolContext(self.db, self.ex.workspace_id, agent, self.ex.id, self.wf.id)
        mem = agent.memory_config or {}
        sys_parts = [agent.system_prompt or f"You are {agent.name}.", f"Role: {agent.role}"]
        if agent.objectives:
            sys_parts.append("Objectives:\n" + "\n".join(f"- {o}" for o in agent.objectives))
        task_text = json.dumps(state.get("input") or {})[:2000]
        with self.lock:
            if mem.get("conversation", True):
                prev = knowledge.search_memory(self.db, self.ex.workspace_id, scope="conversation", agent_id=agent.id, workflow_id=self.wf.id, k=2)
                if prev:
                    sys_parts.append("Your previous outputs in this workflow (conversation memory):\n" + "\n---\n".join(m.content[:600] for m in prev))
            if mem.get("workflow", True):
                wm = knowledge.search_memory(self.db, self.ex.workspace_id, query=task_text, scope="workflow", workflow_id=self.wf.id, k=3)
                if wm:
                    sys_parts.append("Workflow memory:\n" + "\n".join(f"- {m.content[:300]}" for m in wm))
            if mem.get("knowledge"):
                hits = knowledge.search_chunks(self.db, self.ex.workspace_id, f"{instruction} {task_text}", int(mem.get("top_k", 3)))
                if hits:
                    sys_parts.append("Relevant knowledge base excerpts:\n" + "\n---\n".join(f"[{h['document']}] {h['text'][:700]}" for h in hits))
            tools = specs_for(tctx)
        prev_outputs = [(k, v) for k, v in (state.get("outputs") or {}).items() if k != nid]
        user = render(instruction, state).strip() or "Complete your part of the task."
        user += "\n\nWorkflow input:\n" + json.dumps(state.get("input") or {}, indent=1)[:4000]
        if prev_outputs:
            user += "\n\nOutputs from other agents so far:\n" + "\n\n".join(f"[{v.get('agent', k)}]\n{str(v.get('text'))[:2500]}" for k, v in prev_outputs)
        for k, v in prev_outputs:
            j = v.get("json")
            if isinstance(j, dict) and j.get("feedback") and j.get("approved") is False:
                user += f"\n\nReviewer feedback: {j['feedback']}"
        if state.get("instructions"):
            user += "\n\nHuman reviewer instructions:\n" + "\n".join(f"- {i}" for i in state["instructions"])
        if extra:
            user += "\n\n" + extra
        if agent.output_schema:
            user += "\n\nReturn ONLY a JSON object that validates against this JSON Schema.\nOUTPUT_SCHEMA: " + json.dumps(agent.output_schema)
        messages = [{"role": "system", "content": "\n\n".join(sys_parts)}, {"role": "user", "content": user}]
        with self.lock:
            for m in messages:
                self.db.add(Message(execution_id=self.ex.id, node_id=nid, agent_id=agent.id, role=m["role"], content=m["content"][:20000]))
            self.db.commit()
        self.emit("message", nid, agent.id, role="user", content=user[:4000])

        node_retries = int((self.nodes[nid].get("data") or {}).get("retries", 2))
        deadline = time.time() + agent.timeout_s
        schema_fixes = 0
        steps = 0
        while True:
            self.check()
            if time.time() > deadline:
                raise NodeFailed(f"Agent '{agent.name}' exceeded its {agent.timeout_s}s timeout")
            steps += 1
            use_tools = tools if steps <= agent.max_steps else []
            res = None
            for attempt in range(node_retries + 1):
                try:
                    res = prov.chat(messages, use_tools, agent.model, agent.temperature, agent.max_tokens, json_mode=bool(agent.output_schema) and not use_tools)
                    break
                except ProviderError as e:
                    if not e.retryable or attempt == node_retries:
                        raise NodeFailed(f"{agent.provider} error for agent '{agent.name}': {e}", retryable=e.retryable)
                    self.emit("retry", nid, agent.id, attempt=attempt + 1, error=str(e)[:300])
                    self.sleep(min(2 ** attempt, 20))
            self.record_usage(agent, res)
            if res.tool_calls and use_tools:
                assistant = {"role": "assistant", "content": res.content, "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in res.tool_calls]}
                messages.append(assistant)
                for c in res.tool_calls:
                    self.emit("tool_call", nid, agent.id, tool=c.name, arguments=c.arguments, call_id=c.id)
                    with self.lock:
                        result = run_tool(tctx, c.name, c.arguments)
                    payload = json.loads(json.dumps(result.get("result") if result["ok"] else result.get("error"), default=str))
                    self.emit("tool_result", nid, agent.id, tool=c.name, call_id=c.id, ok=result["ok"], result=payload, ms=result.get("ms"))
                    content = json.dumps(result.get("result") if result["ok"] else {"error": result.get("error")}, default=str)[:12000]
                    messages.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": content})
                    with self.lock:
                        self.db.add(Message(execution_id=self.ex.id, node_id=nid, agent_id=agent.id, role="tool", content=f"[{c.name}] {content}"))
                        self.db.commit()
                continue
            text = res.content or ""
            parsed = parse_json(text) if (agent.output_schema or text.strip().startswith(("{", "[", "```"))) else None
            if agent.output_schema:
                errors = ["no JSON object found"] if parsed is None else [e.message for e in jsonschema.Draft202012Validator(agent.output_schema).iter_errors(parsed)][:5]
                if errors:
                    if schema_fixes < 2:
                        schema_fixes += 1
                        self.emit("retry", nid, agent.id, reason="output schema validation failed", errors=errors)
                        messages.append({"role": "assistant", "content": text})
                        messages.append({"role": "user", "content": f"Your output did not match the schema: {errors}. Return ONLY the corrected JSON.\nOUTPUT_SCHEMA: {json.dumps(agent.output_schema)}"})
                        continue
                    raise NodeFailed(f"Agent '{agent.name}' output failed schema validation: {errors}")
            with self.lock:
                self.db.add(Message(execution_id=self.ex.id, node_id=nid, agent_id=agent.id, role="assistant", content=text[:20000], tokens=res.tokens_out))
                self.db.commit()
            self.emit("message", nid, agent.id, role="assistant", content=text[:6000], provider=res.provider, model=res.model, demo=res.provider == "demo")
            if (agent.memory_config or {}).get("conversation", True):
                with self.lock:
                    knowledge.add_memory(self.db, self.ex.workspace_id, "conversation", text[:3000], agent_id=agent.id, workflow_id=self.wf.id, execution_id=self.ex.id)
            return {"agent": agent.name, "agent_id": agent.id, "text": text, "json": parsed, "visit": visit}

    def record_usage(self, agent: Agent, res):
        with self.lock:
            self.db.add(UsageRecord(workspace_id=self.ex.workspace_id, execution_id=self.ex.id, agent_id=agent.id, provider=res.provider, model=res.model,
                                    tokens_in=res.tokens_in, tokens_out=res.tokens_out, cost_usd=res.cost_usd, estimated=not res.usage_reported))
            self.ex.tokens_in += res.tokens_in
            self.ex.tokens_out += res.tokens_out
            self.ex.cost_usd = round(self.ex.cost_usd + res.cost_usd, 6)
            self.db.commit()
        LLM_TOKENS.labels(provider=res.provider, direction="in").inc(res.tokens_in)
        LLM_TOKENS.labels(provider=res.provider, direction="out").inc(res.tokens_out)

    # ---------- node implementations ----------
    def _cached(self, nid: str, visit: int):
        key = f"{nid}#{visit}"
        if key in self.cache:
            self.emit("replayed", nid, note="result restored from checkpoint")
            return key, self.cache[key]
        return key, None

    def _set_current(self, nid: str, agent_id: int | None = None):
        with self.lock:
            self.ex.current_node, self.ex.current_agent_id = nid, agent_id
            self.db.commit()

    def node_start(self, nid):
        def fn(state: State):
            v = self.visit(nid)
            key, c = self._cached(nid, v)
            if c is not None:
                return c
            upd = {"trail": [nid], "last": None}
            self.save_cache(key, upd)
            return upd
        return fn

    def node_agent(self, nid):
        def fn(state: State):
            self.check()
            v = self.visit(nid)
            d = self.nodes[nid].get("data") or {}
            if v > int(d.get("max_visits", 5)):
                raise NodeFailed(f"Node '{self.label(nid)}' exceeded max_visits ({d.get('max_visits', 5)})")
            key, c = self._cached(nid, v)
            if c is not None:
                return c
            agent = self.agents.get(int(d["agent_id"]))
            if not agent:
                raise NodeFailed(f"Agent {d.get('agent_id')} no longer exists")
            self._set_current(nid, agent.id)
            self.emit("node_started", nid, agent.id, label=self.label(nid), agent=agent.name, visit=v)
            t0 = time.perf_counter()
            out = self.call_agent(nid, agent, state, d.get("instruction", ""), visit=v)
            ms = round((time.perf_counter() - t0) * 1000, 1)
            NODE_LATENCY.observe(ms / 1000)
            self.emit("node_completed", nid, agent.id, label=self.label(nid), ms=ms, preview=out["text"][:400])
            upd = {"outputs": {nid: out}, "last": {"node": nid, **out}, "trail": [nid]}
            self.save_cache(key, upd)
            return upd
        return fn

    def node_condition(self, nid):
        def fn(state: State):
            v = self.visit(nid)
            d = self.nodes[nid].get("data") or {}
            key, c = self._cached(nid, v)
            if c is not None:
                return c
            branch, why = d.get("default"), "default branch"
            if v > int(d.get("max_visits", 3)):
                branch, why = d.get("on_max_visits", d.get("default")), f"max visits ({d.get('max_visits', 3)}) reached"
            else:
                for r in d.get("rules", []):
                    if eval_rule(r, state):
                        branch, why = r["target"], f"rule matched: {r.get('field') or 'output'} {r['op']} {r.get('value')}"
                        break
            self.emit("routed", nid, label=self.label(nid), branch=branch, reason=why, visit=v)
            upd = {"route": {nid: branch}, "trail": [nid]}
            self.save_cache(key, upd)
            return upd
        return fn

    def node_approval(self, nid):
        def fn(state: State):
            self.check()
            v = self.visit(nid)
            d = self.nodes[nid].get("data") or {}
            key, c = self._cached(nid, v)
            if c is not None:
                return c
            with self.lock:
                ap = self.db.scalar(select(Approval).where(Approval.execution_id == self.ex.id, Approval.node_key == key))
            if ap is None:
                src = d.get("review_from")  # which node's output the human reviews (defaults to the latest output)
                last = ((state.get("outputs") or {}).get(src) if src else None) or state.get("last") or {}
                with self.lock:
                    ap = Approval(execution_id=self.ex.id, workspace_id=self.ex.workspace_id, node_key=key, title=d.get("title") or self.label(nid),
                                  proposed={"message": d.get("message", "Review the proposed result before the workflow continues."), "from": last.get("agent"), "content": str(last.get("text", ""))[:8000]})
                    self.db.add(ap)
                    self.db.commit()
                self._set_current(nid)
                self.emit("approval_requested", nid, label=self.label(nid), approval_id=ap.id, title=ap.title, proposed=ap.proposed)
                raise Paused()
            if ap.status == "pending":
                raise Paused()
            if ap.status == "rejected":
                raise Rejected(f"Rejected at '{ap.title}'" + (f": {ap.instructions}" if ap.instructions else ""))
            self.emit("approval_decided", nid, approval_id=ap.id, decision=ap.status, instructions=ap.instructions)
            upd = {"trail": [nid], "instructions": [ap.instructions] if ap.instructions else []}
            self.save_cache(key, upd)
            return upd
        return fn

    def node_supervisor(self, nid):
        def fn(state: State):
            self.check()
            v = self.visit(nid)
            d = self.nodes[nid].get("data") or {}
            key, c = self._cached(nid, v)
            if c is not None:
                return c
            workers = d.get("workers") or []
            names = {w: self.label(w) for w in workers}
            done = [names[w] for w in workers if w in (state.get("outputs") or {})]
            agent = self.agents.get(int(d["agent_id"]))
            if v > int(d.get("max_rounds", len(workers) + 2)):
                nxt, reason = "FINISH", "max rounds reached"
            else:
                self._set_current(nid, agent.id)
                self.emit("node_started", nid, agent.id, label=self.label(nid), agent=agent.name, visit=v)
                extra = (f"You are the supervisor. Workers: {', '.join(names.values())}\nCompleted: {', '.join(done)}\n"
                         'Decide who acts next. Reply ONLY with JSON: {"next": "<worker name or FINISH>", "reason": "..."}')
                out = self.call_agent(nid, agent, state, d.get("instruction", ""), extra=extra, visit=v)
                choice = (out.get("json") or parse_json(out["text"]) or {}).get("next", "FINISH")
                by_name = {n.lower(): w for w, n in names.items()}
                nxt = by_name.get(str(choice).lower(), "FINISH" if str(choice).upper() == "FINISH" else None)
                reason = (out.get("json") or {}).get("reason", "")
                if nxt is None:
                    nxt, reason = "FINISH", f"unknown worker '{choice}' chosen; finishing"
            self.emit("routed", nid, label=self.label(nid), branch=nxt if nxt == "FINISH" else names[nxt], reason=reason, visit=v)
            upd = {"route": {nid: nxt}, "trail": [nid]}
            self.save_cache(key, upd)
            return upd
        return fn

    def node_end(self, nid):
        def fn(state: State):
            d = self.nodes[nid].get("data") or {}
            src = d.get("output_from")
            out = (state.get("outputs") or {}).get(src) if src else state.get("last")
            out = out or {}
            final = {"text": out.get("text", ""), "json": out.get("json"), "from_agent": out.get("agent"), "end_node": nid,
                     "agents": {v.get("agent", k): v.get("text", "")[:2000] for k, v in (state.get("outputs") or {}).items()}}
            if self.ver.output_schema:
                data = out.get("json") if out.get("json") is not None else parse_json(out.get("text", ""))
                errs = ["no JSON output"] if data is None else [e.message for e in jsonschema.Draft202012Validator(self.ver.output_schema).iter_errors(data)][:5]
                if errs:
                    raise NodeFailed(f"Workflow output failed validation: {errs}")
            self.final = final
            return {"trail": [nid]}
        return fn

    # ---------- compile & run ----------
    def compile(self):
        g = StateGraph(State)
        makers = {"start": self.node_start, "agent": self.node_agent, "condition": self.node_condition, "approval": self.node_approval, "supervisor": self.node_supervisor, "end": self.node_end}
        for nid, n in self.nodes.items():
            g.add_node(nid, makers[n["type"]](nid))
        start = next(n for n in self.nodes.values() if n["type"] == "start")["id"]
        g.add_edge(START, start)
        joins: dict[str, list[str]] = {}
        for nid, n in self.nodes.items():
            edges = self.out[nid]
            if n["type"] == "end":
                g.add_edge(nid, END)
            elif n["type"] in ("condition", "supervisor"):
                mapping = {(e.get("label") if n["type"] == "condition" else (e.get("label") if e.get("label") == "FINISH" else e["target"])): e["target"] for e in edges}
                g.add_conditional_edges(nid, (lambda s, nid=nid: (s.get("route") or {}).get(nid)), mapping)
            else:
                for e in edges:
                    if (self.nodes[e["target"]].get("data") or {}).get("wait_for_all"):
                        joins.setdefault(e["target"], []).append(nid)
                    else:
                        g.add_edge(nid, e["target"])
        for target, sources in joins.items():
            g.add_edge(sources if len(sources) > 1 else sources[0], target)
        return g.compile()

    def run(self):
        ex = self.ex
        if ex.status in ("succeeded", "failed", "cancelled", "timed_out"):
            return
        resumed = bool(self.cache)
        ex.status, ex.attempts = "running", ex.attempts + 1
        ex.started_at = ex.started_at or utcnow()
        self.db.commit()
        started = ex.started_at
        self.deadline = (started + timedelta(seconds=self.timeout_s) - utcnow()).total_seconds() + time.time()
        self.emit("execution_resumed" if resumed else "execution_started", workflow=self.wf.name, version=ex.workflow_version, input=ex.input)
        attempt = 0
        while True:
            self.visits = {}
            try:
                app = self.compile()
                app.invoke({"input": ex.input, "outputs": {}, "route": {}, "trail": [], "instructions": []}, config={"recursion_limit": self.max_steps})
                self.finish("succeeded", output=self.final)
                return
            except Paused:
                self.set_status("waiting_approval")
                self.emit("execution_paused", ex.current_node, reason="waiting for human approval")
                return
            except Cancelled:
                self.finish("cancelled", error="Cancelled by user")
                return
            except TimedOut:
                self.finish("timed_out", error=f"Execution exceeded the workflow timeout of {self.timeout_s}s")
                return
            except Rejected as e:
                self.finish("failed", error=str(e))
                return
            except NodeFailed as e:
                if e.retryable and attempt < self.retries:
                    attempt += 1
                    self.emit("retry", None, scope="execution", attempt=attempt, error=str(e)[:300], note="completed nodes will be replayed from checkpoint")
                    self.sleep(min(5 * attempt, 30))
                    continue
                self.finish("failed", error=str(e))
                return
            except Exception as e:  # GraphRecursionError and unexpected errors
                log.exception("execution %s crashed", ex.id)
                name = type(e).__name__
                msg = f"Step limit ({self.max_steps}) reached — check loop conditions" if "Recursion" in name else f"{name}: {str(e)[:500]}"
                self.finish("failed", error=msg)
                return

    def set_status(self, status: str):
        with self.lock:
            self.ex.status = status
            self.db.commit()

    def finish(self, status: str, output=None, error: str | None = None):
        with self.lock:
            ex = self.ex
            ex.status, ex.output, ex.error, ex.finished_at = status, output, error, utcnow()
            ex.current_node = None if status == "succeeded" else ex.current_node
            ex.duration_ms = round((ex.finished_at - ex.started_at).total_seconds() * 1000, 1) if ex.started_at else None
            self.db.commit()
        EXECUTIONS.labels(status=status).inc()
        self.emit(f"execution_{status}", output_preview=(output or {}).get("text", "")[:500] if output else None, error=error, tokens_in=ex.tokens_in, tokens_out=ex.tokens_out, cost_usd=ex.cost_usd, duration_ms=ex.duration_ms)
        if status == "succeeded" and output and output.get("text"):
            with self.lock:
                knowledge.add_memory(self.db, ex.workspace_id, "workflow", f"Result of run {ex.id[:8]} for input {json.dumps(ex.input)[:200]}: {output['text'][:1500]}",
                                     workflow_id=self.wf.id, execution_id=ex.id, meta={"source": "execution result"})

    def close(self):
        self.db.close()


def run_execution(execution_id: str, sleep=time.sleep):
    r = Runner(execution_id, sleep=sleep)
    try:
        r.run()
    finally:
        r.close()
