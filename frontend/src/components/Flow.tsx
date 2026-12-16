import { Handle, MarkerType, Position } from "@xyflow/react";
import { Bot, CheckSquare, Flag, GitBranch, Play, Users } from "lucide-react";

export const NODE_META: Record<string, { color: string; label: string; icon: any; help: string }> = {
  start: { color: "#10b981", label: "Start", icon: Play, help: "Entry point; receives the workflow input." },
  agent: { color: "#6366f1", label: "Agent", icon: Bot, help: "Runs an agent. Several outgoing edges run their targets in parallel." },
  condition: { color: "#f59e0b", label: "Condition", icon: GitBranch, help: "Routes to a labelled branch based on rules over earlier outputs." },
  supervisor: { color: "#ec4899", label: "Supervisor", icon: Users, help: "An agent that repeatedly picks the next worker, or FINISH." },
  approval: { color: "#0ea5e9", label: "Human approval", icon: CheckSquare, help: "Pauses until a person approves or rejects." },
  end: { color: "#64748b", label: "End", icon: Flag, help: "Produces the workflow output." },
};

const STATUS_RING: Record<string, string> = { running: "0 0 0 3px #38bdf8", done: "0 0 0 2px #10b981", failed: "0 0 0 3px #ef4444", waiting: "0 0 0 3px #f59e0b" };

export function WfNode({ data, selected }: any) {
  const m = NODE_META[data.type] || NODE_META.agent;
  const Icon = m.icon;
  return (
    <div className="rounded-xl border bg-white px-3 py-2 text-left shadow-sm" style={{ borderColor: m.color, minWidth: 160, boxShadow: data.status ? STATUS_RING[data.status] : selected ? `0 0 0 2px ${m.color}55` : undefined }}>
      {data.type !== "start" && <Handle type="target" position={Position.Left} />}
      <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide" style={{ color: m.color }}><Icon className="h-3 w-3" />{m.label}{data.visits > 1 && <span className="ml-auto rounded bg-slate-100 px-1 text-slate-500">×{data.visits}</span>}</div>
      <div className="text-sm font-semibold text-slate-800">{data.label || m.label}</div>
      {data.sub && <div className="max-w-[180px] truncate text-[11px] text-slate-500">{data.sub}</div>}
      {data.type !== "end" && <Handle type="source" position={Position.Right} />}
    </div>
  );
}

export const nodeTypes = { wf: WfNode };

export function toFlow(graph: any, agents: Record<number, any> = {}, status: Record<string, string> = {}, visits: Record<string, number> = {}) {
  const nodes = (graph?.nodes || []).map((n: any) => ({
    id: n.id, type: "wf", position: n.position || { x: 0, y: 0 },
    data: { ...n.data, type: n.type, status: status[n.id], visits: visits[n.id],
      sub: n.type === "agent" || n.type === "supervisor" ? agents[n.data?.agent_id]?.name : n.type === "condition" ? `default → ${n.data?.default || "?"}` : n.type === "approval" ? n.data?.title : undefined },
  }));
  const edges = (graph?.edges || []).map((e: any) => ({ id: e.id, source: e.source, target: e.target, label: e.label, markerEnd: { type: MarkerType.ArrowClosed }, labelStyle: { fontSize: 10, fontWeight: 600 }, style: { stroke: "#94a3b8" } }));
  return { nodes, edges };
}

export function fromFlow(nodes: any[], edges: any[]) {
  return {
    nodes: nodes.map((n) => {
      const { type, status, visits, sub, ...data } = n.data;
      return { id: n.id, type, position: { x: Math.round(n.position.x), y: Math.round(n.position.y) }, data };
    }),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, ...(e.label ? { label: e.label } : {}) })),
  };
}
