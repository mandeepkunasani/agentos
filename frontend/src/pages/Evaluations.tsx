import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Play, Plus } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtMs, useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, Empty, ErrorBox, Field, inputCls, Modal, PageHeader, statusTone } from "../components/ui";

const pct = (v: any) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);
const METRIC_LABELS: Record<string, string> = { completion_rate: "Task completion", avg_similarity: "Expected vs actual", avg_contains_rate: "Required phrases", schema_valid_rate: "Schema valid", tool_success_rate: "Tool success" };

export default function Evaluations() {
  const { data, loading, error, reload } = useApi<any[]>("/evaluations");
  const wfs = useApi<any[]>("/workflows");
  const agents = useApi<any[]>("/agents");
  const { hasRole } = useAuth();
  const [sel, setSel] = useState<number | null>(null);
  const [runId, setRunId] = useState<number | null>(null);
  const run = useApi<any>(runId ? `/evaluations/runs/${runId}` : null);
  const [cmp, setCmp] = useState<{ a?: number; b?: number }>({});
  const [cmpRes, setCmpRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: "", workflow_id: "", reviewer_agent_id: "", cases: '[\n  {"input": {"topic": "smart home devices"}, "expected": "Smart-home devices are the fastest-growing line.", "must_contain": ["smart"]}\n]' });

  useEffect(() => { if (data?.length && sel === null) setSel(data[0].id); }, [data]);
  useEffect(() => {
    if (run.data?.status === "running") { const t = setTimeout(() => { run.reload(true); reload(true); }, 1500); return () => clearTimeout(t); }
  }, [run.data]);
  const ev = data?.find((e) => e.id === sel);
  const start = async () => { setErr(null); try { const r = await api<any>(`/evaluations/${sel}/run`, { method: "POST" }); setRunId(r.run_id); reload(true); } catch (e: any) { setErr(e.message); } };
  const create = async () => {
    setErr(null);
    try { const e = await api<any>("/evaluations", { method: "POST", json: { name: form.name, workflow_id: Number(form.workflow_id), reviewer_agent_id: form.reviewer_agent_id ? Number(form.reviewer_agent_id) : null, cases: JSON.parse(form.cases) } }); setOpen(false); await reload(true); setSel(e.id); }
    catch (e: any) { setErr(e instanceof SyntaxError ? "Cases must be valid JSON" : e.message); }
  };
  const compare = async () => { try { setCmpRes(await api(`/evaluations/compare?a=${cmp.a}&b=${cmp.b}`)); } catch (e: any) { setErr(e.message); } };

  return (
    <div className="space-y-4">
      <PageHeader title="Evaluation centre" subtitle="Run test cases through a workflow and score completion, similarity to expected output, structured-output validity, duration, tool success, reviewer-agent feedback and human ratings."
        actions={hasRole("owner") && <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> New evaluation</Button>} />
      {err && <ErrorBox error={err} />}
      <Async loading={loading} error={error} data={data} onRetry={reload} empty={(d) => d.length === 0}>
        {(rows) => (
          <div className="grid gap-4 lg:grid-cols-4">
            <Card title="Suites">
              <ul className="space-y-1">{rows.map((e) => <li key={e.id}><button onClick={() => { setSel(e.id); setRunId(null); setCmpRes(null); }} className={`w-full rounded px-2 py-1.5 text-left text-sm ${sel === e.id ? "bg-brand-50 text-brand-700" : "hover:bg-slate-50"}`}>{e.name}<div className="text-[11px] text-slate-400">{e.workflow} · {e.cases.length} cases · {e.runs.length} runs</div></button></li>)}</ul>
            </Card>
            {ev && (
              <div className="space-y-4 lg:col-span-3">
                <Card title={ev.name} actions={<Button onClick={start}><Play className="h-4 w-4" /> Run evaluation</Button>}>
                  <p className="text-xs text-slate-500">Workflow: <b>{ev.workflow}</b> · reviewer agent: {agents.data?.find((a) => a.id === ev.reviewer_agent_id)?.name || "none"} · human checkpoints are auto-approved during evaluation runs.</p>
                  <details className="mt-2"><summary className="cursor-pointer text-xs text-brand-700">Test cases</summary><pre className="mt-1 max-h-60 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(ev.cases, null, 2)}</pre></details>
                  {ev.runs.length > 0 && (
                    <div className="mt-3 h-56"><ResponsiveContainer><BarChart data={ev.runs.slice().reverse().map((r: any) => ({ run: `#${r.id} v${r.workflow_version}`, ...Object.fromEntries(Object.keys(METRIC_LABELS).map((k) => [METRIC_LABELS[k], r.metrics?.[k] ?? null])) }))}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="run" fontSize={11} /><YAxis domain={[0, 1]} fontSize={11} /><Tooltip /><Legend />
                      {Object.values(METRIC_LABELS).map((l, i) => <Bar key={l} dataKey={l} fill={["#6366f1", "#10b981", "#f59e0b", "#0ea5e9", "#ec4899"][i]} />)}
                    </BarChart></ResponsiveContainer></div>
                  )}
                  <table className="mt-3 min-w-full text-sm">
                    <thead><tr className="text-left text-xs uppercase text-slate-500"><th>Run</th><th>Status</th><th>Version</th><th>Completion</th><th>Similarity</th><th>Reviewer</th><th>Human</th><th>Avg time</th><th>When</th><th>Compare</th></tr></thead>
                    <tbody>{ev.runs.map((r: any) => (
                      <tr key={r.id} className={`border-t ${runId === r.id ? "bg-brand-50" : ""}`}>
                        <td className="py-1"><button className="text-brand-700" onClick={() => setRunId(r.id)}>#{r.id}</button></td><td><Badge tone={statusTone(r.status)}>{r.status}</Badge></td><td>v{r.workflow_version}</td>
                        <td>{pct(r.metrics?.completion_rate)}</td><td>{pct(r.metrics?.avg_similarity)}</td><td>{r.metrics?.avg_reviewer_score ?? "—"}</td><td>{r.metrics?.avg_human_rating ?? "—"}</td><td>{fmtMs(r.metrics?.avg_duration_ms)}</td><td className="text-xs">{fmtDate(r.created_at)}</td>
                        <td className="text-xs"><label><input type="radio" name="a" checked={cmp.a === r.id} onChange={() => setCmp({ ...cmp, a: r.id })} /> A</label> <label><input type="radio" name="b" checked={cmp.b === r.id} onChange={() => setCmp({ ...cmp, b: r.id })} /> B</label></td>
                      </tr>))}</tbody>
                  </table>
                  {cmp.a && cmp.b && cmp.a !== cmp.b && <Button size="sm" variant="secondary" className="mt-2" onClick={compare}>Compare #{cmp.a} vs #{cmp.b}</Button>}
                </Card>
                {cmpRes && (
                  <Card title={`Comparison: run #${cmpRes.a.id} (v${cmpRes.a.version}) vs #${cmpRes.b.id} (v${cmpRes.b.version})`}>
                    <table className="min-w-full text-sm"><thead><tr className="text-left text-xs uppercase text-slate-500"><th>Metric</th><th>A</th><th>B</th><th>Δ</th></tr></thead>
                      <tbody>{cmpRes.metrics.map((m: any) => <tr key={m.metric} className="border-t"><td className="py-1">{m.metric}</td><td>{String(m.a ?? "—")}</td><td>{String(m.b ?? "—")}</td><td className={m.delta > 0 ? "text-emerald-600" : m.delta < 0 ? "text-rose-600" : ""}>{m.delta ?? ""}</td></tr>)}</tbody></table>
                  </Card>
                )}
                {runId && (
                  <Card title={`Run #${runId} results`}>
                    <Async loading={run.loading} error={run.error} data={run.data}>
                      {(r) => r.status === "running" && !r.results.length ? <Empty title="Running…" hint="Cases execute one by one; this updates automatically." /> : (
                        <div className="space-y-2">{r.results.map((c: any, i: number) => (
                          <div key={i} className="rounded-lg border p-3 text-sm">
                            <div className="flex flex-wrap items-center gap-2"><b>Case {i + 1}</b><code className="text-xs">{JSON.stringify(c.input)}</code><Badge tone={c.completed ? "green" : "red"}>{c.status}</Badge>
                              <Link className="ml-auto text-xs text-brand-700" to={`/executions/${c.execution_id}`}>execution →</Link></div>
                            <div className="mt-1 flex flex-wrap gap-3 text-xs text-slate-600">
                              <span>similarity {pct(c.similarity)}</span><span>phrases {pct(c.contains_rate)}{c.missing_phrases?.length ? ` (missing: ${c.missing_phrases.join(", ")})` : ""}</span>
                              <span>schema {c.schema_valid === null ? "n/a" : c.schema_valid ? "valid" : "invalid"}</span><span>tools {pct(c.tool_success_rate)} of {c.tool_calls}</span><span>{fmtMs(c.duration_ms)}</span>
                              {c.reviewer && <span>reviewer {c.reviewer.score ?? "—"}/10 {c.reviewer.feedback && `“${c.reviewer.feedback}”`}</span>}
                            </div>
                            <details><summary className="cursor-pointer text-xs text-brand-700">output</summary><pre className="whitespace-pre-wrap text-[11px]">{c.output_preview}</pre></details>
                          </div>))}</div>
                      )}
                    </Async>
                  </Card>
                )}
              </div>
            )}
          </div>
        )}
      </Async>
      <Modal open={open} onClose={() => setOpen(false)} title="New evaluation suite" wide>
        <div className="grid gap-3 md:grid-cols-3">
          <Field label="Name"><input className={inputCls} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Workflow"><select className={inputCls} value={form.workflow_id} onChange={(e) => setForm({ ...form, workflow_id: e.target.value })}><option value="">Choose…</option>{(wfs.data || []).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Field>
          <Field label="Reviewer agent (optional)"><select className={inputCls} value={form.reviewer_agent_id} onChange={(e) => setForm({ ...form, reviewer_agent_id: e.target.value })}><option value="">None</option>{(agents.data || []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
        </div>
        <Field label="Cases (JSON): input, expected, must_contain[], output_schema"><textarea className={inputCls + " mt-2 font-mono text-xs"} rows={10} value={form.cases} onChange={(e) => setForm({ ...form, cases: e.target.value })} /></Field>
        <Button className="mt-3" onClick={create} disabled={!form.name || !form.workflow_id}>Create</Button>
      </Modal>
    </div>
  );
}
