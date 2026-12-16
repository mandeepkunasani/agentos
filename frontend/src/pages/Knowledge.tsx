import { useRef, useState } from "react";
import { Search, Trash2, Upload } from "lucide-react";
import { api, upload } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, Empty, ErrorBox, inputCls, PageHeader, Table } from "../components/ui";

export default function Knowledge() {
  const docs = useApi<any[]>("/documents");
  const agents = useApi<any[]>("/agents");
  const { hasRole } = useAuth();
  const [tab, setTab] = useState<"docs" | "memory">("docs");
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<any>(null);
  const [mq, setMq] = useState("");
  const [scope, setScope] = useState("");
  const mem = useApi<any[]>(`/memories?limit=100${mq ? `&q=${encodeURIComponent(mq)}` : ""}${scope ? `&scope=${scope}` : ""}`);
  const [newMem, setNewMem] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const agentName = (id: number) => agents.data?.find((a) => a.id === id)?.name || (id ? `#${id}` : "—");
  const act = async (fn: () => Promise<any>) => { setErr(null); setBusy(true); try { await fn(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };

  return (
    <div className="space-y-4">
      <PageHeader title="Knowledge & memory" subtitle="Workspace documents for retrieval (pgvector), CSV datasets for the SQL/CSV tools, and agent/workflow memory."
        actions={<div className="flex gap-1"><Button variant={tab === "docs" ? "primary" : "secondary"} onClick={() => setTab("docs")}>Knowledge base</Button><Button variant={tab === "memory" ? "primary" : "secondary"} onClick={() => setTab("memory")}>Memory</Button></div>} />
      {err && <ErrorBox error={err} />}
      {tab === "docs" ? (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Documents" className="lg:col-span-2" actions={<>
            <input ref={fileRef} type="file" accept=".txt,.md,.csv,.json,.pdf" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) act(async () => { await upload("/documents", f); docs.reload(true); }); e.target.value = ""; }} />
            <Button size="sm" loading={busy} onClick={() => fileRef.current?.click()}><Upload className="h-3 w-3" /> Upload</Button></>}>
            <Async loading={docs.loading} error={docs.error} data={docs.data}>
              {(rows) => <Table rows={rows} empty="No documents yet" columns={[
                { key: "filename", label: "Document", render: (d) => <div><div className="font-medium">{d.filename}</div><div className="max-w-md truncate text-xs text-slate-500">{d.preview}</div></div> },
                { key: "kind", label: "Type", render: (d) => <>{d.kind} {d.is_dataset && <Badge tone="blue">dataset</Badge>}</> },
                { key: "chunk_count", label: "Chunks" }, { key: "size_bytes", label: "Size", render: (d) => `${(d.size_bytes / 1024).toFixed(1)} KB` },
                { key: "created_at", label: "Added", render: (d) => fmtDate(d.created_at) },
                { key: "x", label: "", render: (d) => <button aria-label="Delete document" onClick={() => confirm(`Delete ${d.filename}?`) && act(async () => { await api(`/documents/${d.id}`, { method: "DELETE" }); docs.reload(true); })}><Trash2 className="h-4 w-4 text-slate-400 hover:text-rose-600" /></button> },
              ]} />}
            </Async>
            <p className="mt-2 text-[11px] text-slate-500">TXT, Markdown, JSON, PDF and CSV up to 15 MB. Text is chunked and embedded; CSV files also become queryable datasets.</p>
          </Card>
          <Card title="Semantic search">
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); act(async () => setHits(await api(`/knowledge/search?q=${encodeURIComponent(q)}`))); }}>
              <input aria-label="Search knowledge" className={inputCls} placeholder="Ask the knowledge base…" value={q} onChange={(e) => setQ(e.target.value)} /><Button type="submit"><Search className="h-4 w-4" /></Button>
            </form>
            {hits && <p className="mt-2 text-[11px] text-slate-500">Embeddings: {hits.embedding === "local" ? "local hashing (lexical, offline)" : hits.embedding}</p>}
            <ul className="mt-3 space-y-2">{(hits?.results || []).map((h: any, i: number) => (
              <li key={i} className="rounded border p-2 text-xs"><div className="flex justify-between"><b>{h.document}</b><Badge>{h.score.toFixed(3)}</Badge></div><div className="mt-1 line-clamp-4 text-slate-600">{h.text}</div></li>))}</ul>
            {hits && !hits.results.length && <Empty title="No matches" />}
          </Card>
        </div>
      ) : (
        <Card title="Memory" actions={<div className="flex gap-2">
          <input aria-label="Search memory" className={inputCls + " w-56"} placeholder="Semantic search…" value={mq} onChange={(e) => setMq(e.target.value)} />
          <select aria-label="Scope" className={inputCls + " w-40"} value={scope} onChange={(e) => setScope(e.target.value)}><option value="">All scopes</option><option value="conversation">conversation</option><option value="workflow">workflow</option></select>
          {hasRole("owner") && <Button size="sm" variant="danger" onClick={() => confirm("Delete all memories in this view?") && act(async () => { await api(`/memories${scope ? `?scope=${scope}` : ""}`, { method: "DELETE" }); mem.reload(true); })}>Clear</Button>}
        </div>}>
          <div className="mb-3 flex gap-2">
            <input aria-label="New memory" className={inputCls} placeholder="Add a workflow memory (e.g. 'Reports go to the CFO every Monday')" value={newMem} onChange={(e) => setNewMem(e.target.value)} />
            <Button disabled={!newMem.trim()} onClick={() => act(async () => { await api("/memories", { method: "POST", json: { content: newMem, scope: "workflow" } }); setNewMem(""); mem.reload(true); })}>Add</Button>
          </div>
          <Async loading={mem.loading} error={mem.error} data={mem.data}>
            {(rows) => <Table rows={rows} empty="No memories" columns={[
              { key: "scope", label: "Scope", render: (m) => <Badge tone={m.scope === "workflow" ? "violet" : "blue"}>{m.scope}</Badge> },
              { key: "agent_id", label: "Agent", render: (m) => agentName(m.agent_id) },
              { key: "content", label: "Content", render: (m) => <span className="block max-w-xl truncate text-xs" title={m.content}>{m.content}</span> },
              { key: "meta", label: "Source", render: (m) => <span className="text-xs text-slate-500">{m.meta?.source || (m.execution_id ? `run ${m.execution_id.slice(0, 8)}` : "")}</span> },
              { key: "created_at", label: "Created", render: (m) => fmtDate(m.created_at) },
              { key: "x", label: "", render: (m) => <button aria-label="Delete memory" onClick={() => act(async () => { await api(`/memories/${m.id}`, { method: "DELETE" }); mem.reload(true); })}><Trash2 className="h-4 w-4 text-slate-400 hover:text-rose-600" /></button> },
            ]} />}
          </Async>
          <p className="mt-2 text-[11px] text-slate-500">Conversation memory = each agent's previous outputs in a workflow. Workflow memory = shared long-term facts (run results, save_memory tool, manual entries). Memory never crosses workspaces.</p>
        </Card>
      )}
    </div>
  );
}
