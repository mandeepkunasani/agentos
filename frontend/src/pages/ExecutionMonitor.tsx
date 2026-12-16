import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Background, Controls, ReactFlow, useEdgesState, useNodesState } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Ban, RotateCcw, Star } from "lucide-react";
import { api } from "../lib/api";
import { fmtDate, fmtMs, fmtNum, useApi } from "../lib/hooks";
import { useExecutionEvents } from "../lib/live";
import { Badge, Button, Card, ErrorBox, Field, inputCls, PageHeader, Spinner, Stat, statusTone } from "../components/ui";
import { nodeTypes, toFlow } from "../components/Flow";

const EV_TONE: Record<string, any> = { node_started: "blue", node_completed: "green", tool_call: "violet", tool_result: "violet", routed: "amber", approval_requested: "amber", retry: "red", replayed: "slate", message: "slate" };

function Pretty({ v }: { v: any }) {
  return <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-[11px]">{typeof v === "string" ? v : JSON.stringify(v, null, 2)}</pre>;
}

export default function ExecutionMonitor() {
  const { id } = useParams();
  const { data, loading, error, reload } = useApi<any>(`/executions/${id}`);
  const agentsQ = useApi<any[]>("/agents");
  const live = useExecutionEvents(id, (e) => { if (["node_completed", "approval_requested", "execution_paused", "routed", "tool_result"].includes(e.type) || e.type.startsWith("execution_")) reload(true); });
  const [tab, setTab] = useState<"timeline" | "messages" | "output" | "usage">("timeline");
  const [instructions, setInstructions] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [rating, setRating] = useState(0);

  const agents = useMemo(() => Object.fromEntries((agentsQ.data || []).map((a) => [a.id, a])), [agentsQ.data]);
  const events = useMemo(() => {
    const byseq = new Map<number, any>();
    (data?.events || []).forEach((e: any) => byseq.set(e.seq, e));
    live.events.forEach((e) => e.seq && byseq.set(e.seq, e));
    return [...byseq.values()].sort((a, b) => a.seq - b.seq);
  }, [data, live.events]);
  const status = live.events.length ? (live.events.filter((e) => e.type.startsWith("execution_")).slice(-1)[0]?.type.replace("execution_", "") || data?.status) : data?.status;
  const nodeStatus: Record<string, string> = {};
  const visits: Record<string, number> = {};
  events.forEach((e) => {
    if (!e.node_id) return;
    if (e.type === "node_started") { nodeStatus[e.node_id] = "running"; visits[e.node_id] = (visits[e.node_id] || 0) + 1; }
    if (e.type === "node_completed" || e.type === "routed" || e.type === "approval_decided" || e.type === "replayed") nodeStatus[e.node_id] = "done";
    if (e.type === "approval_requested") nodeStatus[e.node_id] = "waiting";
  });
  if (data?.status === "failed" && data.current_node) nodeStatus[data.current_node] = "failed";
  const flow = useMemo(() => toFlow(data?.graph, agents, nodeStatus, visits), [data?.graph, agents, JSON.stringify(nodeStatus), JSON.stringify(visits)]);
  const [fNodes, setFNodes, onFNodesChange] = useNodesState<any>([]);
  const [fEdges, setFEdges] = useEdgesState<any>([]);
  useEffect(() => {
    // keep measured positions; only refresh node data (status / visits)
    setFNodes((prev) => flow.nodes.map((n: any) => { const p = prev.find((x) => x.id === n.id); return p ? { ...p, data: n.data } : n; }));
    setFEdges(flow.edges);
  }, [flow]);

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} />;
  const pending = (data.approvals || []).filter((a: any) => a.status === "pending");
  const act = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); reload(true); } catch (e: any) { setErr(e.message); } };
  const isDemo = events.some((e) => e.type === "message" && e.payload?.demo);

  return (
    <div className="space-y-4">
      <PageHeader title={`${data.workflow} — run ${data.id.slice(0, 8)}`} subtitle={<>v{data.workflow_version} · started {fmtDate(data.started_at || data.created_at)} · <Badge tone={live.connected ? "green" : "slate"}>{live.connected ? "live" : "reconnecting"}</Badge></>}
        actions={<>
          <Badge tone={statusTone(status)}>{status?.replace("_", " ")}</Badge>
          {["queued", "running", "waiting_approval"].includes(status) && <Button variant="danger" size="sm" onClick={() => act(() => api(`/executions/${id}/cancel`, { method: "POST" }))}><Ban className="h-3 w-3" /> Cancel</Button>}
          {["failed", "timed_out"].includes(status) && <Button size="sm" onClick={() => act(() => api(`/executions/${id}/retry`, { method: "POST" }))}><RotateCcw className="h-3 w-3" /> Retry from checkpoint</Button>}
        </>} />
      {err && <ErrorBox error={err} />}
      {data.error && <ErrorBox error={data.error} />}
      {isDemo && <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">This run used the local demo provider: responses come from rules, not a language model.</div>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Stat label="Current node" value={<span className="text-base">{data.current_node || "—"}</span>} />
        <Stat label="Agent" value={<span className="text-base">{agents[data.current_agent_id]?.name || "—"}</span>} />
        <Stat label="Duration" value={fmtMs(data.duration_ms)} />
        <Stat label="Tokens in / out" value={<span className="text-base">{fmtNum(data.tokens_in)} / {fmtNum(data.tokens_out)}</span>} hint={data.usage?.some((u: any) => u.estimated) ? "estimated" : "provider-reported"} />
        <Stat label="Est. cost" value={`$${(data.cost_usd || 0).toFixed(5)}`} />
        <Stat label="Attempts" value={data.attempts} />
      </div>
      {pending.map((a: any) => (
        <Card key={a.id} title={`Approval required: ${a.title}`} className="border-amber-300">
          <p className="mb-2 text-sm text-slate-600">{a.proposed?.message} {a.proposed?.from && <>Proposed by <b>{a.proposed.from}</b>:</>}</p>
          <Pretty v={a.proposed?.content} />
          <Field label="Instructions / reason (optional)"><textarea aria-label="Approval instructions" className={inputCls} rows={2} value={instructions} onChange={(e) => setInstructions(e.target.value)} /></Field>
          <div className="mt-2 flex gap-2">
            <Button onClick={() => act(() => api(`/approvals/${a.id}/decide`, { method: "POST", json: { decision: "approve", instructions: instructions || null } }))}>Approve & resume</Button>
            <Button variant="danger" onClick={() => act(() => api(`/approvals/${a.id}/decide`, { method: "POST", json: { decision: "reject", instructions: instructions || null } }))}>Reject</Button>
          </div>
        </Card>
      ))}
      <div className="grid gap-4 lg:grid-cols-5">
        <Card title="Workflow graph" className="lg:col-span-2">
          <div className="h-[420px]"><ReactFlow key={fNodes.length} nodes={fNodes} edges={fEdges} onNodesChange={onFNodesChange} nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: 0.25 }} nodesDraggable={false} nodesConnectable={false} proOptions={{ hideAttribution: true }}><Background /><Controls showInteractive={false} /></ReactFlow></div>
          <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-slate-500"><span>🔵 running</span><span>🟢 done</span><span>🟠 waiting approval</span><span>🔴 failed</span><span>×n = visits (loops)</span></div>
        </Card>
        <Card className="lg:col-span-3" title={<div className="flex gap-1">{(["timeline", "messages", "output", "usage"] as const).map((t) => <Button key={t} size="sm" variant={tab === t ? "primary" : "ghost"} onClick={() => setTab(t)}>{t}</Button>)}</div>}>
          {tab === "timeline" && (
            <ol className="max-h-[520px] space-y-1.5 overflow-y-auto text-xs">
              {events.filter((e) => e.type !== "message").map((e) => (
                <li key={e.seq} className="rounded border border-slate-100 p-2">
                  <div className="flex items-center gap-2"><span className="text-slate-400">#{e.seq}</span><Badge tone={EV_TONE[e.type] || statusTone(e.type.replace("execution_", ""))}>{e.type.replace(/_/g, " ")}</Badge>
                    {e.node_id && <code>{e.node_id}</code>}{e.agent_id && <span className="text-slate-500">{agents[e.agent_id]?.name}</span>}<span className="ml-auto text-slate-400">{e.created_at?.slice(11, 19)}</span></div>
                  {e.type === "tool_call" && <div className="mt-1"><b>{e.payload.tool}</b> <code className="text-[10px]">{JSON.stringify(e.payload.arguments).slice(0, 300)}</code></div>}
                  {e.type === "tool_result" && <div className="mt-1"><Badge tone={e.payload.ok ? "green" : "red"}>{e.payload.ok ? "ok" : "error"}</Badge> {e.payload.ms != null && `${e.payload.ms} ms`}<details><summary className="cursor-pointer text-brand-700">result</summary><Pretty v={e.payload.result} /></details></div>}
                  {e.type === "routed" && <div className="mt-1">→ <b>{e.payload.branch}</b> <span className="text-slate-500">({e.payload.reason})</span></div>}
                  {e.type === "retry" && <div className="mt-1 text-rose-700">{e.payload.error || e.payload.reason} {e.payload.errors && JSON.stringify(e.payload.errors)}</div>}
                  {e.type === "node_completed" && <div className="mt-1 text-slate-600">{fmtMs(e.payload.ms)} · {String(e.payload.preview || "").slice(0, 200)}</div>}
                  {e.type.startsWith("execution_") && e.payload?.error && <div className="mt-1 text-rose-700">{e.payload.error}</div>}
                </li>
              ))}
            </ol>
          )}
          {tab === "messages" && (
            <div className="max-h-[520px] space-y-2 overflow-y-auto">
              {data.messages.filter((m: any) => m.role !== "system").map((m: any) => (
                <div key={m.id} className={`rounded-lg p-2 text-xs ${m.role === "assistant" ? "bg-brand-50" : m.role === "tool" ? "bg-violet-50" : "bg-slate-50"}`}>
                  <div className="mb-1 font-semibold">{m.role} · {agents[m.agent_id]?.name || ""} <span className="font-normal text-slate-400">{m.node_id}</span></div>
                  <div className="whitespace-pre-wrap">{m.content.slice(0, 4000)}</div>
                </div>
              ))}
            </div>
          )}
          {tab === "output" && (
            <div className="space-y-3">
              <Field label="Input"><Pretty v={data.input} /></Field>
              {data.output ? (<>
                <Field label={`Final result (from ${data.output.from_agent || "workflow"})`}><div className="max-h-80 overflow-auto whitespace-pre-wrap rounded border p-3 text-sm">{data.output.text}</div></Field>
                {data.output.json && <Field label="Structured output"><Pretty v={data.output.json} /></Field>}
                <details><summary className="cursor-pointer text-xs text-brand-700">All agent outputs</summary>{Object.entries(data.output.agents || {}).map(([k, v]: any) => <div key={k} className="mt-2"><b className="text-xs">{k}</b><Pretty v={v} /></div>)}</details>
                <div className="flex items-center gap-2 border-t pt-3 text-sm">Rate this result:
                  {[1, 2, 3, 4, 5].map((n) => <button key={n} aria-label={`${n} stars`} onClick={() => { setRating(n); act(() => api(`/executions/${id}/rating`, { method: "POST", json: { rating: n } })); }}><Star className={`h-5 w-5 ${n <= (rating || data.ratings?.[0]?.rating || 0) ? "fill-amber-400 text-amber-400" : "text-slate-300"}`} /></button>)}
                </div>
              </>) : <p className="text-sm text-slate-500">No output yet.</p>}
            </div>
          )}
          {tab === "usage" && (
            <table className="min-w-full text-sm"><thead><tr className="text-left text-xs uppercase text-slate-500"><th>Agent</th><th>Model</th><th>Calls</th><th>Tokens in</th><th>Tokens out</th><th>Cost</th><th /></tr></thead>
              <tbody>{data.usage.map((u: any, i: number) => <tr key={i} className="border-t"><td className="py-1">{u.agent}</td><td>{u.provider}/{u.model}</td><td>{u.calls}</td><td>{fmtNum(u.tokens_in)}</td><td>{fmtNum(u.tokens_out)}</td><td>${u.cost_usd.toFixed(5)}</td><td>{u.estimated && <Badge tone="amber">estimated</Badge>}</td></tr>)}</tbody></table>
          )}
        </Card>
      </div>
      <p className="text-xs text-slate-400"><Link to="/runs" className="text-brand-700">← Run history</Link></p>
    </div>
  );
}
