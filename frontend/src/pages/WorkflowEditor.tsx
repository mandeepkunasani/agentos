import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { addEdge, Background, Controls, MarkerType, MiniMap, ReactFlow, useEdgesState, useNodesState } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { CheckCircle2, Play, Plus, Save, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useApi } from "../lib/hooks";
import { Badge, Button, Card, ErrorBox, Field, inputCls, Modal, PageHeader, Spinner } from "../components/ui";
import { fromFlow, NODE_META, nodeTypes, toFlow } from "../components/Flow";

const STARTER = {
  nodes: [{ id: "start", type: "start", position: { x: 0, y: 120 }, data: { label: "Start" } }, { id: "end", type: "end", position: { x: 600, y: 120 }, data: { label: "End" } }],
  edges: [],
};

export default function WorkflowEditor() {
  const { id } = useParams();
  const nav = useNavigate();
  const { hasRole, user } = useAuth();
  const canEdit = hasRole("owner") || user?.platform_role === "admin";
  const wf = useApi<any>(id ? `/workflows/${id}` : null);
  const agentsQ = useApi<any[]>("/agents");
  const agents = useMemo(() => Object.fromEntries((agentsQ.data || []).map((a) => [a.id, a])), [agentsQ.data]);
  const [nodes, setNodes, onNodesChange] = useNodesState<any>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<any>([]);
  const [meta, setMeta] = useState({ name: "", description: "", input_schema: "", output_schema: "", settings: { timeout_s: 900, max_steps: 60, retries: 1 } });
  const [selNode, setSelNode] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [runOpen, setRunOpen] = useState(false);
  const [runInput, setRunInput] = useState('{\n  "topic": "smart home devices",\n  "audience": "executives"\n}');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const g = id ? wf.data?.graph : STARTER;
    if (!g || !agentsQ.data) return;
    const f = toFlow(g, agents);
    setNodes(f.nodes); setEdges(f.edges);
    if (wf.data) setMeta({ name: wf.data.name, description: wf.data.description, input_schema: wf.data.input_schema ? JSON.stringify(wf.data.input_schema, null, 2) : "", output_schema: wf.data.output_schema ? JSON.stringify(wf.data.output_schema, null, 2) : "", settings: wf.data.settings || meta.settings });
  }, [wf.data, agentsQ.data]);

  const onConnect = useCallback((c: any) => setEdges((es) => addEdge({ ...c, id: `${c.source}-${c.target}-${Date.now() % 10000}`, markerEnd: { type: MarkerType.ArrowClosed } }, es)), [setEdges]);
  const node = nodes.find((n) => n.id === selNode);
  const edge = edges.find((e) => e.id === selEdge);
  const updNode = (patch: any) => setNodes((ns) => ns.map((n) => (n.id === selNode ? { ...n, data: { ...n.data, ...patch, sub: patch.agent_id ? agents[patch.agent_id]?.name : n.data.sub } } : n)));
  const add = (type: string) => {
    const nid = `${type}_${Math.random().toString(36).slice(2, 6)}`;
    const firstAgent = agentsQ.data?.[0]?.id;
    const data: any = { type, label: NODE_META[type].label };
    if (type === "agent" || type === "supervisor") { data.agent_id = firstAgent; data.instruction = ""; data.sub = agents[firstAgent]?.name; }
    if (type === "supervisor") { data.workers = []; data.max_rounds = 6; }
    if (type === "condition") { data.rules = []; data.default = "default"; data.max_visits = 3; }
    if (type === "approval") data.title = "Approve to continue";
    setNodes((ns) => [...ns, { id: nid, type: "wf", position: { x: 250 + Math.random() * 120, y: 60 + Math.random() * 200 }, data }]);
    setSelNode(nid); setSelEdge(null);
  };
  const body = () => ({ name: meta.name, description: meta.description, graph: fromFlow(nodes, edges), input_schema: meta.input_schema.trim() ? JSON.parse(meta.input_schema) : null,
    output_schema: meta.output_schema.trim() ? JSON.parse(meta.output_schema) : null, settings: { timeout_s: Number(meta.settings.timeout_s), max_steps: Number(meta.settings.max_steps), retries: Number(meta.settings.retries) } });

  const validate = async () => {
    setMsg(null);
    try { const r = await api<any>("/workflows/validate", { method: "POST", json: body() }); setErrors(r.errors); if (r.valid) setMsg("Workflow is valid."); }
    catch (e: any) { setErrors([e instanceof SyntaxError ? "Schemas must be valid JSON" : e.message]); }
  };
  const save = async () => {
    setBusy(true); setMsg(null); setErrors([]);
    try {
      const w = id ? await api<any>(`/workflows/${id}`, { method: "PUT", json: body() }) : await api<any>("/workflows", { method: "POST", json: body() });
      setMsg(`Saved as version ${w.version}.`);
      if (!id) nav(`/workflows/${w.id}`); else wf.reload(true);
    } catch (e: any) {
      try { const j = JSON.parse(e.message); setErrors(j.errors || [j.message]); } catch { setErrors([e instanceof SyntaxError ? "Schemas must be valid JSON" : e.message]); }
    } finally { setBusy(false); }
  };
  const run = async () => {
    try {
      const ex = await api<any>(`/workflows/${id}/execute`, { method: "POST", json: { input: JSON.parse(runInput || "{}") }, headers: { "Idempotency-Key": crypto.randomUUID?.() || String(Date.now()) } });
      nav(`/executions/${ex.id}`);
    } catch (e: any) { setErrors([e instanceof SyntaxError ? "Input must be valid JSON" : e.message]); setRunOpen(false); }
  };

  if ((id && wf.loading && !wf.data) || agentsQ.loading) return <Spinner />;
  if (wf.error) return <ErrorBox error={wf.error} />;
  const supervisorWorkers: string[] = node?.data?.workers || [];

  return (
    <div className="space-y-3">
      <PageHeader title={id ? meta.name : "New workflow"} subtitle={id ? `Version ${wf.data?.version} · saving creates a new version; running executions keep theirs.` : "Add nodes, connect them, configure each node, then save."}
        actions={<>
          <Button variant="secondary" onClick={validate}><CheckCircle2 className="h-4 w-4" /> Validate</Button>
          {canEdit && <Button variant="secondary" loading={busy} onClick={save}><Save className="h-4 w-4" /> Save</Button>}
          {id && <Button onClick={() => setRunOpen(true)}><Play className="h-4 w-4" /> Run</Button>}
        </>} />
      {errors.length > 0 && <ErrorBox error={errors.join(" • ")} />}
      {msg && <div className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{msg}</div>}
      <div className="grid gap-3 lg:grid-cols-4">
        <div className="space-y-3">
          <Card title="Workflow">
            <div className="space-y-2">
              <Field label="Name"><input className={inputCls} value={meta.name} onChange={(e) => setMeta({ ...meta, name: e.target.value })} /></Field>
              <Field label="Description"><textarea className={inputCls} rows={2} value={meta.description} onChange={(e) => setMeta({ ...meta, description: e.target.value })} /></Field>
              <div className="grid grid-cols-3 gap-2">
                <Field label="Timeout s"><input className={inputCls} type="number" value={meta.settings.timeout_s} onChange={(e) => setMeta({ ...meta, settings: { ...meta.settings, timeout_s: Number(e.target.value) } })} /></Field>
                <Field label="Max steps"><input className={inputCls} type="number" value={meta.settings.max_steps} onChange={(e) => setMeta({ ...meta, settings: { ...meta.settings, max_steps: Number(e.target.value) } })} /></Field>
                <Field label="Retries"><input className={inputCls} type="number" value={meta.settings.retries} onChange={(e) => setMeta({ ...meta, settings: { ...meta.settings, retries: Number(e.target.value) } })} /></Field>
              </div>
              <Field label="Input schema (JSON Schema)"><textarea className={inputCls + " font-mono text-[11px]"} rows={4} value={meta.input_schema} onChange={(e) => setMeta({ ...meta, input_schema: e.target.value })} /></Field>
              <Field label="Output schema (optional)"><textarea className={inputCls + " font-mono text-[11px]"} rows={2} value={meta.output_schema} onChange={(e) => setMeta({ ...meta, output_schema: e.target.value })} /></Field>
            </div>
          </Card>
          {canEdit && (
            <Card title="Add node">
              <div className="grid grid-cols-2 gap-2">
                {["agent", "condition", "supervisor", "approval", "end"].map((t) => {
                  const M = NODE_META[t];
                  return <button key={t} onClick={() => add(t)} title={M.help} className="flex items-center gap-1.5 rounded-lg border px-2 py-1.5 text-xs hover:bg-slate-50" style={{ borderColor: M.color + "66" }}><Plus className="h-3 w-3" style={{ color: M.color }} />{M.label}</button>;
                })}
              </div>
              <p className="mt-2 text-[11px] text-slate-500">Drag from a node's right handle to another node to connect. Several edges out of one node run in parallel; tick "wait for all" on a node to join branches.</p>
            </Card>
          )}
        </div>
        <div className="lg:col-span-2">
          <div className="h-[640px] rounded-xl border border-slate-200 bg-white">
            <ReactFlow nodes={nodes} edges={edges} onNodesChange={canEdit ? onNodesChange : undefined} onEdgesChange={canEdit ? onEdgesChange : undefined} onConnect={canEdit ? onConnect : undefined}
              nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: 0.2 }} onNodeClick={(_, n) => { setSelNode(n.id); setSelEdge(null); }} onEdgeClick={(_, e) => { setSelEdge(e.id); setSelNode(null); }} onPaneClick={() => { setSelNode(null); setSelEdge(null); }}
              deleteKeyCode={canEdit ? ["Backspace", "Delete"] : null} proOptions={{ hideAttribution: true }}>
              <Background /><Controls /><MiniMap pannable zoomable />
            </ReactFlow>
          </div>
        </div>
        <div>
          <Card title={node ? `${NODE_META[node.data.type].label} node` : edge ? "Edge" : "Inspector"} actions={canEdit && (node || edge) && (node?.data.type !== "start") && (
            <button aria-label="Delete selected" onClick={() => { if (node) { setNodes((ns) => ns.filter((n) => n.id !== node.id)); setEdges((es) => es.filter((e) => e.source !== node.id && e.target !== node.id)); } if (edge) setEdges((es) => es.filter((e) => e.id !== edge.id)); setSelNode(null); setSelEdge(null); }}>
              <Trash2 className="h-4 w-4 text-slate-400 hover:text-rose-600" /></button>)}>
            {!node && !edge && <p className="text-sm text-slate-500">Select a node or edge to configure it.</p>}
            {edge && (
              <div className="space-y-2 text-sm">
                <div className="text-xs text-slate-500">{edge.source} → {edge.target}</div>
                <Field label="Label (branch name)" hint="Required on edges leaving a Condition; FINISH on the supervisor's exit edge."><input className={inputCls} value={edge.label || ""} onChange={(e) => setEdges((es) => es.map((x) => (x.id === edge.id ? { ...x, label: e.target.value } : x)))} /></Field>
              </div>
            )}
            {node && (
              <div className="space-y-2 text-sm">
                <p className="text-[11px] text-slate-500">{NODE_META[node.data.type].help}</p>
                <Field label="Label"><input className={inputCls} value={node.data.label || ""} onChange={(e) => updNode({ label: e.target.value })} /></Field>
                {(node.data.type === "agent" || node.data.type === "supervisor") && (<>
                  <Field label="Agent"><select className={inputCls} value={node.data.agent_id || ""} onChange={(e) => updNode({ agent_id: Number(e.target.value) })}>{(agentsQ.data || []).map((a) => <option key={a.id} value={a.id}>{a.name} ({a.role})</option>)}</select></Field>
                  <Field label="Instruction" hint="Use {field} for workflow input values and {outputs.node_id} for earlier outputs."><textarea className={inputCls} rows={4} value={node.data.instruction || ""} onChange={(e) => updNode({ instruction: e.target.value })} /></Field>
                </>)}
                {node.data.type === "agent" && (<>
                  <div className="grid grid-cols-2 gap-2">
                    <Field label="Retries"><input type="number" min={0} max={5} className={inputCls} value={node.data.retries ?? 2} onChange={(e) => updNode({ retries: Number(e.target.value) })} /></Field>
                    <Field label="Max visits"><input type="number" min={1} max={10} className={inputCls} value={node.data.max_visits ?? 5} onChange={(e) => updNode({ max_visits: Number(e.target.value) })} /></Field>
                  </div>
                  <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={!!node.data.wait_for_all} onChange={(e) => updNode({ wait_for_all: e.target.checked })} /> Wait for all incoming branches (join)</label>
                </>)}
                {node.data.type === "supervisor" && (<>
                  <Field label="Workers"><div className="space-y-1">{nodes.filter((n) => n.data.type === "agent").map((n) => (
                    <label key={n.id} className="flex items-center gap-2 text-xs"><input type="checkbox" checked={supervisorWorkers.includes(n.id)} onChange={() => updNode({ workers: supervisorWorkers.includes(n.id) ? supervisorWorkers.filter((w) => w !== n.id) : [...supervisorWorkers, n.id] })} />{n.data.label}</label>))}</div></Field>
                  <Field label="Max rounds"><input type="number" min={1} className={inputCls} value={node.data.max_rounds ?? 6} onChange={(e) => updNode({ max_rounds: Number(e.target.value) })} /></Field>
                  <p className="text-[11px] text-slate-500">Connect the supervisor to each worker and each worker back to it, plus one edge labelled FINISH.</p>
                </>)}
                {node.data.type === "condition" && (<>
                  <Field label="Rules (first match wins)" hint='[{"source": "review", "field": "approved", "op": "eq", "value": true, "target": "approved"}] · ops: eq ne contains not_contains gt lt exists not_exists'>
                    <textarea className={inputCls + " font-mono text-[11px]"} rows={6} defaultValue={JSON.stringify(node.data.rules || [], null, 1)} key={node.id} onBlur={(e) => { try { updNode({ rules: JSON.parse(e.target.value) }); } catch { setErrors(["Condition rules must be valid JSON"]); } }} /></Field>
                  <div className="grid grid-cols-2 gap-2">
                    <Field label="Default branch"><input className={inputCls} value={node.data.default || ""} onChange={(e) => updNode({ default: e.target.value })} /></Field>
                    <Field label="Max visits"><input type="number" className={inputCls} value={node.data.max_visits ?? 3} onChange={(e) => updNode({ max_visits: Number(e.target.value) })} /></Field>
                  </div>
                  <Field label="Branch when max visits reached"><input className={inputCls} value={node.data.on_max_visits || ""} onChange={(e) => updNode({ on_max_visits: e.target.value })} placeholder="(default branch)" /></Field>
                </>)}
                {node.data.type === "approval" && (<>
                  <Field label="Title"><input className={inputCls} value={node.data.title || ""} onChange={(e) => updNode({ title: e.target.value })} /></Field>
                  <Field label="Message to reviewer"><textarea className={inputCls} rows={3} value={node.data.message || ""} onChange={(e) => updNode({ message: e.target.value })} /></Field>
                  <Field label="Show output of node"><select className={inputCls} value={node.data.review_from || ""} onChange={(e) => updNode({ review_from: e.target.value || undefined })}><option value="">(latest output)</option>{nodes.filter((n) => n.data.type === "agent").map((n) => <option key={n.id} value={n.id}>{n.data.label}</option>)}</select></Field>
                </>)}
                {node.data.type === "end" && (
                  <Field label="Output from node"><select className={inputCls} value={node.data.output_from || ""} onChange={(e) => updNode({ output_from: e.target.value || undefined })}><option value="">(latest output)</option>{nodes.filter((n) => n.data.type === "agent").map((n) => <option key={n.id} value={n.id}>{n.data.label}</option>)}</select></Field>
                )}
                <div className="pt-1 text-[11px] text-slate-400">id: <code>{node.id}</code></div>
              </div>
            )}
          </Card>
          {id && wf.data?.versions && <Card title="Versions" className="mt-3"><ul className="text-xs">{wf.data.versions.map((v: any) => <li key={v.version}>v{v.version} · {v.nodes} nodes · {new Date(v.created_at).toLocaleString()} {v.version === wf.data.version && <Badge tone="green">current</Badge>}</li>)}</ul></Card>}
        </div>
      </div>
      <Modal open={runOpen} onClose={() => setRunOpen(false)} title={`Run ${meta.name}`}>
        <Field label="Input (JSON)" hint={meta.input_schema ? "Validated against the workflow's input schema." : undefined}><textarea className={inputCls + " font-mono text-xs"} rows={8} value={runInput} onChange={(e) => setRunInput(e.target.value)} /></Field>
        <Button className="mt-3 w-full" onClick={run}><Play className="h-4 w-4" /> Start execution</Button>
      </Modal>
    </div>
  );
}
