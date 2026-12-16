"""Workflow graph validation.

Graph JSON:
  nodes: [{id, type: start|agent|condition|approval|supervisor|end, data: {...}, position}]
  edges: [{id, source, target, label?}]

Rules: exactly one start, at least one end, all references valid, every node reachable from start
and able to reach an end, condition branches labelled with a default, supervisors wired to their
workers (and workers back), and every cycle passes through a condition or supervisor node (so loops
are always bounded by routing logic + max visits).
"""
from collections import defaultdict

NODE_TYPES = {"start", "agent", "condition", "approval", "supervisor", "end"}
ROUTERS = {"condition", "supervisor"}
CONDITION_OPS = {"eq", "ne", "contains", "not_contains", "gt", "lt", "exists", "not_exists"}


class GraphError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def validate_graph(graph: dict, agent_ids: set[int]) -> list[str]:
    errs: list[str] = []
    nodes = {n.get("id"): n for n in graph.get("nodes", [])}
    edges = graph.get("edges", [])
    if len(nodes) != len(graph.get("nodes", [])):
        errs.append("Node ids must be unique")
    for nid, n in nodes.items():
        if n.get("type") not in NODE_TYPES:
            errs.append(f"Node {nid}: unknown type '{n.get('type')}'")
    starts = [n for n in nodes.values() if n.get("type") == "start"]
    ends = [n for n in nodes.values() if n.get("type") == "end"]
    if len(starts) != 1:
        errs.append("Workflow needs exactly one Start node")
    if not ends:
        errs.append("Workflow needs at least one End node")
    out, inc = defaultdict(list), defaultdict(list)
    for e in edges:
        if e.get("source") not in nodes or e.get("target") not in nodes:
            errs.append(f"Edge {e.get('id')} references a missing node")
            continue
        out[e["source"]].append(e)
        inc[e["target"]].append(e)
    for nid, n in nodes.items():
        t, d = n.get("type"), n.get("data") or {}
        if t in ("agent", "supervisor"):
            if not d.get("agent_id") or int(d["agent_id"]) not in agent_ids:
                errs.append(f"Node '{d.get('label') or nid}': choose an agent from this workspace")
        if t == "start" and inc[nid]:
            errs.append("Start node cannot have incoming edges")
        if t == "end" and out[nid]:
            errs.append("End node cannot have outgoing edges")
        if t not in ("end",) and not out[nid]:
            errs.append(f"Node '{d.get('label') or nid}' has no outgoing edge")
        if t == "condition":
            labels = {e.get("label") for e in out[nid]}
            if None in labels or "" in labels:
                errs.append(f"Condition '{d.get('label') or nid}': every outgoing edge needs a label (branch name)")
            if d.get("default") not in labels:
                errs.append(f"Condition '{d.get('label') or nid}': default branch must match an outgoing edge label")
            for r in d.get("rules", []):
                if r.get("op") not in CONDITION_OPS:
                    errs.append(f"Condition '{d.get('label') or nid}': unknown operator {r.get('op')}")
                if r.get("target") not in labels:
                    errs.append(f"Condition '{d.get('label') or nid}': rule target '{r.get('target')}' has no matching edge")
        if t == "supervisor":
            workers = d.get("workers") or []
            if not workers:
                errs.append(f"Supervisor '{d.get('label') or nid}': add at least one worker")
            targets = {e["target"] for e in out[nid]}
            for w in workers:
                if w not in nodes:
                    errs.append(f"Supervisor worker '{w}' does not exist")
                    continue
                if w not in targets:
                    errs.append(f"Supervisor must have an edge to worker '{w}'")
                if not any(e["target"] == nid for e in out[w]):
                    errs.append(f"Worker '{w}' must have an edge back to its supervisor")
            if not any(e.get("label") == "FINISH" for e in out[nid]):
                errs.append(f"Supervisor '{d.get('label') or nid}': add an edge labelled FINISH for when the team is done")
    if errs:
        return errs
    # reachability
    start = starts[0]["id"]
    seen, stack = set(), [start]
    while stack:
        x = stack.pop()
        if x in seen:
            continue
        seen.add(x)
        stack.extend(e["target"] for e in out[x])
    for nid in nodes:
        if nid not in seen:
            errs.append(f"Node '{(nodes[nid].get('data') or {}).get('label') or nid}' is unreachable from Start")
    can_end = {n["id"] for n in ends}
    changed = True
    while changed:
        changed = False
        for nid in nodes:
            if nid not in can_end and any(e["target"] in can_end for e in out[nid]):
                can_end.add(nid)
                changed = True
    for nid in nodes:
        if nid not in can_end:
            errs.append(f"Node '{(nodes[nid].get('data') or {}).get('label') or nid}' can never reach an End node")
    # cycles must pass through a router
    plain = {nid for nid, n in nodes.items() if n["type"] not in ROUTERS}
    color: dict[str, int] = {}

    def dfs(u) -> bool:
        color[u] = 1
        for e in out[u]:
            v = e["target"]
            if v not in plain:
                continue
            if color.get(v) == 1 or (color.get(v) is None and dfs(v)):
                return True
        color[u] = 2
        return False

    if any(color.get(n) is None and dfs(n) for n in plain):
        errs.append("Loops must go through a Condition or Supervisor node (otherwise they could run forever)")
    return errs


def outgoing(graph: dict) -> dict[str, list[dict]]:
    out = defaultdict(list)
    for e in graph.get("edges", []):
        out[e["source"]].append(e)
    return out
