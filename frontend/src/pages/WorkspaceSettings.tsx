import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, ErrorBox, Field, inputCls, PageHeader, Table } from "../components/ui";

export default function WorkspaceSettings() {
  const { data, loading, error, reload } = useApi<any>("/workspace");
  const providers = useApi<any[]>("/providers");
  const { user, refreshMe } = useAuth();
  const [name, setName] = useState("");
  const [tools, setTools] = useState<string[]>([]);
  const [m, setM] = useState({ email: "", role: "member" });
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (data) { setName(data.name); setTools(data.enabled_tools); } }, [data]);
  const isOwner = data?.your_role === "owner" || user?.platform_role === "admin";
  const act = async (fn: () => Promise<any>, ok: string) => { setErr(null); setMsg(null); try { await fn(); setMsg(ok); reload(true); } catch (e: any) { setErr(e.message); } };
  return (
    <div className="space-y-4">
      <PageHeader title="Workspace settings" subtitle="Name, tool permissions, members, providers and your account." />
      {err && <ErrorBox error={err} />}
      {msg && <div className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{msg}</div>}
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(w) => (
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="General">
              <Field label="Workspace name"><input className={inputCls} value={name} disabled={!isOwner} onChange={(e) => setName(e.target.value)} /></Field>
              {isOwner && <Button className="mt-2" size="sm" onClick={() => act(async () => { await api("/workspace", { method: "PATCH", json: { name } }); await refreshMe(); }, "Saved")}>Save</Button>}
              <p className="mt-3 text-xs text-slate-500">Your role: <Badge>{w.your_role}</Badge>. Owners manage agents, workflows, members and tools; members run workflows and see their own runs.</p>
            </Card>
            <Card title="Tool permissions">
              <p className="mb-2 text-xs text-slate-500">Disabled tools cannot be called by any agent in this workspace. There is no shell tool and no server file access.</p>
              <div className="space-y-1">{w.available_tools.map((t: any) => (
                <label key={t.name} className="flex items-start gap-2 text-sm"><input type="checkbox" disabled={!isOwner} checked={tools.includes(t.name)} onChange={() => setTools(tools.includes(t.name) ? tools.filter((x) => x !== t.name) : [...tools, t.name])} />
                  <span><code className="text-xs">{t.name}</code> <span className="text-xs text-slate-500">— {t.description}</span></span></label>))}</div>
              {isOwner && <Button className="mt-2" size="sm" onClick={() => act(() => api("/workspace", { method: "PATCH", json: { enabled_tools: tools } }), "Tool permissions saved")}>Save permissions</Button>}
            </Card>
            <Card title="Members">
              <Table rows={w.members.map((x: any) => ({ ...x, id: x.user_id }))} columns={[{ key: "full_name", label: "Name" }, { key: "email", label: "Email" }, { key: "role", label: "Role", render: (x) => <Badge>{x.role}</Badge> },
                { key: "x", label: "", render: (x) => isOwner && x.user_id !== user?.id && <Button size="sm" variant="ghost" onClick={() => act(() => api(`/workspace/members/${x.user_id}`, { method: "DELETE" }), "Removed")}>Remove</Button> }]} />
              {isOwner && (
                <div className="mt-3 flex gap-2">
                  <input aria-label="Member email" className={inputCls} placeholder="registered user's email" value={m.email} onChange={(e) => setM({ ...m, email: e.target.value })} />
                  <select className={inputCls + " w-32"} value={m.role} onChange={(e) => setM({ ...m, role: e.target.value })}><option>member</option><option>owner</option></select>
                  <Button onClick={() => act(() => api("/workspace/members", { method: "POST", json: m }), "Member added")}>Add</Button>
                </div>
              )}
            </Card>
            <Card title="LLM providers">
              <ul className="space-y-2 text-sm">{(providers.data || []).map((p) => (
                <li key={p.name} className="flex items-start justify-between gap-2"><div><b>{p.name}</b> <span className="text-xs text-slate-500">{p.models.join(", ")}</span><div className="text-xs text-slate-500">{p.note}</div></div><Badge tone={p.available ? (p.is_demo ? "amber" : "green") : "slate"}>{p.available ? (p.is_demo ? "demo" : "configured") : "not configured"}</Badge></li>))}</ul>
              <p className="mt-2 text-[11px] text-slate-500">API keys are set as environment variables on the server (.env), never stored in the database or sent to the browser.</p>
            </Card>
            <Card title="Your account">
              <div className="grid gap-2 md:grid-cols-2">
                <Field label="Current password"><input type="password" className={inputCls} value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
                <Field label="New password"><input type="password" className={inputCls} value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
              </div>
              <Button className="mt-2" size="sm" onClick={() => act(() => api("/auth/password", { method: "POST", json: pw }), "Password changed; other sessions were signed out")}>Change password</Button>
            </Card>
          </div>
        )}
      </Async>
    </div>
  );
}
