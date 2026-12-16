import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useApi } from "../lib/hooks";
import { Badge, Button, Card, ErrorBox, Field, inputCls, PageHeader, Spinner } from "../components/ui";

const BLANK = { name: "", description: "", role: "assistant", system_prompt: "", objectives: [] as string[], provider: "demo", model: "demo-local", temperature: 0.3, max_tokens: 1024,
  tools: [] as string[], tool_config: {}, memory_config: { conversation: true, workflow: true, knowledge: false, top_k: 3 }, max_steps: 6, timeout_s: 120, input_schema: null, output_schema: null };

export default function AgentEditor() {
  const { id } = useParams();
  const nav = useNavigate();
  const { hasRole, user } = useAuth();
  const canEdit = hasRole("owner") || user?.platform_role === "admin";
  const existing = useApi<any>(id ? `/agents/${id}` : null);
  const providers = useApi<any[]>("/providers");
  const tools = useApi<any[]>("/tools");
  const docs = useApi<any[]>("/documents");
  const [f, setF] = useState<any>(BLANK);
  const [obj, setObj] = useState("");
  const [inSchema, setInSchema] = useState("");
  const [outSchema, setOutSchema] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (existing.data) {
      const a = existing.data;
      setF({ ...BLANK, ...a });
      setObj((a.objectives || []).join("\n"));
      setInSchema(a.input_schema ? JSON.stringify(a.input_schema, null, 2) : "");
      setOutSchema(a.output_schema ? JSON.stringify(a.output_schema, null, 2) : "");
    }
  }, [existing.data]);
  if (id && existing.loading && !existing.data) return <Spinner />;
  const set = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }));
  const prov = (providers.data || []).find((p) => p.name === f.provider);
  const datasets = (docs.data || []).filter((d) => d.is_dataset);
  const allowed: number[] = f.tool_config?.sql_query?.datasets || [];

  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const body = { ...f, objectives: obj.split("\n").map((s) => s.trim()).filter(Boolean), input_schema: inSchema.trim() ? JSON.parse(inSchema) : null, output_schema: outSchema.trim() ? JSON.parse(outSchema) : null,
        temperature: Number(f.temperature), max_tokens: Number(f.max_tokens), max_steps: Number(f.max_steps), timeout_s: Number(f.timeout_s) };
      for (const k of ["id", "updated_at", "is_demo_provider", "used_in_workflows", "template_key"]) delete (body as any)[k];
      const a = id ? await api<any>(`/agents/${id}`, { method: "PUT", json: body }) : await api<any>("/agents", { method: "POST", json: body });
      nav(`/agents/${a.id}`); existing.reload(true);
    } catch (e: any) { setErr(e instanceof SyntaxError ? "Schemas must be valid JSON" : e.message); } finally { setBusy(false); }
  };
  const del = async () => { if (confirm("Delete this agent?")) { try { await api(`/agents/${id}`, { method: "DELETE" }); nav("/agents"); } catch (e: any) { setErr(e.message); } } };

  return (
    <div className="space-y-4">
      <PageHeader title={id ? f.name || "Agent" : "New agent"} subtitle={id && existing.data?.used_in_workflows?.length ? `Used in: ${existing.data.used_in_workflows.join(", ")}` : "Configure role, model, tools, memory and limits."}
        actions={<>{id && canEdit && <Button variant="secondary" onClick={async () => { const c = await api<any>(`/agents/${id}/duplicate`, { method: "POST" }); nav(`/agents/${c.id}`); }}>Duplicate</Button>}{id && canEdit && <Button variant="danger" onClick={del}>Delete</Button>}</>} />
      {err && <ErrorBox error={err} />}
      {!canEdit && <ErrorBox error="Only workspace owners can edit agents. You can view the configuration." />}
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card title="Identity & instructions">
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="Name"><input className={inputCls} value={f.name} onChange={(e) => set("name", e.target.value)} /></Field>
              <Field label="Role" hint="e.g. researcher, planner, coder, analyst, reviewer, writer, supervisor"><input className={inputCls} value={f.role} onChange={(e) => set("role", e.target.value)} /></Field>
              <div className="md:col-span-2"><Field label="Description"><input className={inputCls} value={f.description} onChange={(e) => set("description", e.target.value)} /></Field></div>
              <div className="md:col-span-2"><Field label="System instructions"><textarea className={inputCls} rows={5} value={f.system_prompt} onChange={(e) => set("system_prompt", e.target.value)} /></Field></div>
              <div className="md:col-span-2"><Field label="Objectives (one per line)"><textarea className={inputCls} rows={3} value={obj} onChange={(e) => setObj(e.target.value)} /></Field></div>
            </div>
          </Card>
          <Card title="Tools & permissions">
            <div className="grid gap-2 md:grid-cols-2">
              {(tools.data || []).map((t) => (
                <label key={t.name} className={`flex items-start gap-2 rounded-lg border p-2 text-sm ${!t.enabled ? "opacity-50" : ""}`}>
                  <input type="checkbox" disabled={!t.enabled} checked={f.tools.includes(t.name)} onChange={() => set("tools", f.tools.includes(t.name) ? f.tools.filter((x: string) => x !== t.name) : [...f.tools, t.name])} />
                  <span><code className="text-xs font-semibold">{t.name}</code>{!t.enabled && <Badge tone="slate">disabled in workspace</Badge>}<span className="block text-xs text-slate-500">{t.description}</span></span>
                </label>
              ))}
            </div>
            {(f.tools.includes("sql_query") || f.tools.includes("csv_analysis")) && (
              <div className="mt-3 rounded-lg bg-slate-50 p-3 text-sm">
                <div className="mb-1 font-medium">Datasets this agent may query</div>
                {datasets.length === 0 ? <span className="text-xs text-slate-500">Upload a CSV in Knowledge to create a dataset.</span> : datasets.map((d) => (
                  <label key={d.id} className="mr-4 inline-flex items-center gap-1 text-xs"><input type="checkbox" checked={allowed.length === 0 || allowed.includes(d.id)}
                    onChange={() => { const cur = allowed.length ? allowed : datasets.map((x) => x.id); const next = cur.includes(d.id) ? cur.filter((x) => x !== d.id) : [...cur, d.id];
                      set("tool_config", { ...f.tool_config, sql_query: { datasets: next }, csv_analysis: { datasets: next } }); }} />{d.filename}</label>
                ))}
                <p className="mt-1 text-[11px] text-slate-500">All boxes ticked = all workspace datasets. SQL runs read-only (SQLite authorizer) with a 5s limit.</p>
              </div>
            )}
          </Card>
          <Card title="Input & output schemas (JSON Schema, optional)">
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="Input schema"><textarea className={inputCls + " font-mono text-xs"} rows={6} value={inSchema} onChange={(e) => setInSchema(e.target.value)} placeholder='{"type": "object"}' /></Field>
              <Field label="Output schema" hint="When set, output is validated and the agent is asked to fix invalid JSON (2 attempts)."><textarea className={inputCls + " font-mono text-xs"} rows={6} value={outSchema} onChange={(e) => setOutSchema(e.target.value)} placeholder='{"type": "object", "properties": {...}}' /></Field>
            </div>
          </Card>
        </div>
        <div className="space-y-4">
          <Card title="Model">
            <div className="space-y-3">
              <Field label="Provider"><select className={inputCls} value={f.provider} onChange={(e) => { const p = (providers.data || []).find((x) => x.name === e.target.value); setF({ ...f, provider: e.target.value, model: p?.models[0] }); }}>
                {(providers.data || []).map((p) => <option key={p.name} value={p.name}>{p.name}{p.is_demo ? " (local demo, no LLM)" : p.available ? "" : " (not configured)"}</option>)}</select></Field>
              {prov && !prov.available && <p className="text-xs text-amber-700">{prov.note}. Runs using this agent will fail with a clear error until configured.</p>}
              {prov?.is_demo && <p className="text-xs text-amber-700">{prov.note}</p>}
              <Field label="Model"><select className={inputCls} value={f.model} onChange={(e) => set("model", e.target.value)}>{(prov?.models || []).map((m: string) => <option key={m}>{m}</option>)}</select></Field>
              <Field label={`Temperature: ${f.temperature}`}><input type="range" min={0} max={1.5} step={0.1} className="w-full" value={f.temperature} onChange={(e) => set("temperature", e.target.value)} /></Field>
              <Field label="Max tokens per call"><input type="number" className={inputCls} value={f.max_tokens} onChange={(e) => set("max_tokens", e.target.value)} /></Field>
            </div>
          </Card>
          <Card title="Limits">
            <div className="space-y-3">
              <Field label="Max execution steps" hint="LLM turns, including tool-use rounds"><input type="number" min={1} max={30} className={inputCls} value={f.max_steps} onChange={(e) => set("max_steps", e.target.value)} /></Field>
              <Field label="Timeout (seconds)"><input type="number" min={5} className={inputCls} value={f.timeout_s} onChange={(e) => set("timeout_s", e.target.value)} /></Field>
            </div>
          </Card>
          <Card title="Memory">
            {["conversation", "workflow", "knowledge"].map((k) => (
              <label key={k} className="mb-1 flex items-center gap-2 text-sm"><input type="checkbox" checked={!!f.memory_config?.[k]} onChange={(e) => set("memory_config", { ...f.memory_config, [k]: e.target.checked })} />
                {k === "conversation" ? "Conversation memory (own past outputs in this workflow)" : k === "workflow" ? "Workflow memory (shared long-term facts)" : "Knowledge base retrieval (RAG)"}</label>
            ))}
            <Field label="Top-k retrieved chunks"><input type="number" min={1} max={10} className={inputCls} value={f.memory_config?.top_k ?? 3} onChange={(e) => set("memory_config", { ...f.memory_config, top_k: Number(e.target.value) })} /></Field>
          </Card>
          {canEdit && <Button className="w-full" loading={busy} onClick={save}>{id ? "Save agent" : "Create agent"}</Button>}
        </div>
      </div>
    </div>
  );
}
