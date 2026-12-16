import { useNavigate, useSearchParams } from "react-router-dom";
import { fmtDate, fmtMs, fmtNum, useApi } from "../lib/hooks";
import { useExecutionEvents } from "../lib/live";
import { Async, Badge, Card, inputCls, PageHeader, Table, statusTone } from "../components/ui";

export default function RunHistory() {
  const [sp, setSp] = useSearchParams();
  const wf = sp.get("workflow_id") || "";
  const st = sp.get("status") || "";
  const ev = sp.get("evals") === "1";
  const q = new URLSearchParams();
  if (wf) q.set("workflow_id", wf);
  if (st) q.set("status", st);
  if (ev) q.set("include_evaluations", "true");
  const { data, loading, error, reload } = useApi<any[]>(`/executions?${q}`);
  useExecutionEvents(null, (e) => { if (e.type.startsWith("execution_")) reload(true); });
  const wfs = useApi<any[]>("/workflows");
  const nav = useNavigate();
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); v ? n.set(k, v) : n.delete(k); setSp(n); };
  return (
    <div>
      <PageHeader title="Run history" subtitle="Every execution is persisted with its events, messages, tool calls, approvals and usage. Members see their own runs." />
      <Card actions={<div className="flex items-center gap-2">
        <select aria-label="Workflow" className={inputCls + " w-56"} value={wf} onChange={(e) => set("workflow_id", e.target.value)}><option value="">All workflows</option>{(wfs.data || []).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select>
        <select aria-label="Status" className={inputCls + " w-44"} value={st} onChange={(e) => set("status", e.target.value)}><option value="">Any status</option>{["queued", "running", "waiting_approval", "succeeded", "failed", "cancelled", "timed_out"].map((s) => <option key={s}>{s}</option>)}</select>
        <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={ev} onChange={(e) => set("evals", e.target.checked ? "1" : "")} /> include evaluation runs</label>
      </div>}>
        <Async loading={loading} error={error} data={data} onRetry={reload}>
          {(rows) => <Table rows={rows} onRowClick={(r) => nav(`/executions/${r.id}`)} empty="No executions yet — run a workflow." columns={[
            { key: "id", label: "Run", render: (r) => <code className="text-xs">{r.id.slice(0, 8)}</code> },
            { key: "workflow", label: "Workflow", render: (r) => <>{r.workflow} <span className="text-xs text-slate-400">v{r.workflow_version}</span>{r.is_evaluation && <Badge tone="violet">eval</Badge>}</> },
            { key: "status", label: "Status", render: (r) => <Badge tone={statusTone(r.status)}>{r.status.replace("_", " ")}</Badge> },
            { key: "input", label: "Input", render: (r) => <span className="block max-w-xs truncate text-xs">{JSON.stringify(r.input)}</span> },
            { key: "tokens", label: "Tokens", render: (r) => fmtNum(r.tokens_in + r.tokens_out) },
            { key: "cost_usd", label: "Cost", render: (r) => `$${r.cost_usd.toFixed(4)}` },
            { key: "duration_ms", label: "Duration", render: (r) => fmtMs(r.duration_ms) },
            { key: "created_at", label: "Started", render: (r) => fmtDate(r.created_at) },
            { key: "error", label: "Error", render: (r) => <span className="block max-w-xs truncate text-xs text-rose-700">{r.error}</span> },
          ]} />}
        </Async>
      </Card>
    </div>
  );
}
