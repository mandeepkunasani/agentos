import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { fmtDate, useApi } from "../lib/hooks";
import { useExecutionEvents } from "../lib/live";
import { Async, Badge, Button, Card, Empty, ErrorBox, inputCls, PageHeader, statusTone } from "../components/ui";

export default function Approvals() {
  const [status, setStatus] = useState("pending");
  const { data, loading, error, reload } = useApi<any[]>(`/approvals?status=${status}`);
  useExecutionEvents(null, (e) => { if (e.type === "approval_requested") reload(true); });
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const decide = async (id: number, decision: string) => {
    setErr(null);
    try { await api(`/approvals/${id}/decide`, { method: "POST", json: { decision, instructions: notes[id] || null } }); reload(true); } catch (e: any) { setErr(e.message); }
  };
  return (
    <div>
      <PageHeader title="Approvals" subtitle="Human-in-the-loop checkpoints. Review the proposed result, add instructions, then approve to resume or reject to stop."
        actions={<select aria-label="Status" className={inputCls + " w-36"} value={status} onChange={(e) => setStatus(e.target.value)}>{["pending", "approved", "rejected"].map((s) => <option key={s}>{s}</option>)}</select>} />
      {err && <div className="mb-3"><ErrorBox error={err} /></div>}
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(rows) => rows.length === 0 ? <Card><Empty title={`No ${status} approvals`} hint="Workflows with a Human approval node pause here." /></Card> : (
          <div className="space-y-4">
            {rows.map((a) => (
              <Card key={a.id} title={a.title} actions={<><Badge tone={statusTone(a.status === "pending" ? "waiting_approval" : a.status === "approved" ? "success" : "rejected")}>{a.status}</Badge><Link className="text-xs text-brand-700" to={`/executions/${a.execution_id}`}>run {a.execution_id.slice(0, 8)} →</Link></>}>
                <p className="mb-2 text-sm text-slate-600">{a.proposed?.message}{a.proposed?.from && <> — proposed by <b>{a.proposed.from}</b></>}</p>
                <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-xs">{a.proposed?.content}</pre>
                {a.status === "pending" ? (
                  <div className="mt-3 space-y-2">
                    <textarea aria-label="Instructions" className={inputCls} rows={2} placeholder="Instructions for downstream agents, or the reason for rejecting" value={notes[a.id] || ""} onChange={(e) => setNotes({ ...notes, [a.id]: e.target.value })} />
                    <div className="flex gap-2"><Button onClick={() => decide(a.id, "approve")}>Approve & resume</Button><Button variant="danger" onClick={() => decide(a.id, "reject")}>Reject</Button></div>
                  </div>
                ) : <p className="mt-2 text-xs text-slate-500">Decided {fmtDate(a.decided_at)}{a.instructions && <> · “{a.instructions}”</>}</p>}
              </Card>
            ))}
          </div>
        )}
      </Async>
    </div>
  );
}
