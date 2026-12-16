import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtNum, useApi } from "../lib/hooks";
import { Async, Badge, Card, ErrorBox, PageHeader, Table, statusTone } from "../components/ui";

export default function Admin() {
  const { user } = useAuth();
  const isAdmin = user?.platform_role === "admin";
  const ov = useApi<any>(isAdmin ? "/admin/overview" : null, 15000);
  const users = useApi<any[]>(isAdmin ? "/admin/users" : null);
  const logs = useApi<any[]>(isAdmin ? "/admin/audit-logs?limit=200" : null);
  if (!isAdmin) return <ErrorBox error="Platform administrators only." />;
  return (
    <div className="space-y-4">
      <PageHeader title="Admin dashboard" subtitle="Platform health, users, usage per workspace and the audit log." />
      <Async loading={ov.loading} error={ov.error} data={ov.data}>
        {(o) => (
          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="Services">
              <ul className="space-y-1 text-sm">{Object.entries(o.services).map(([k, v]: any) => <li key={k} className="flex justify-between"><span>{k.replace("_", " ")}</span>{typeof v === "string" ? <Badge>{v}</Badge> : <Badge tone={statusTone(v.status === "not_configured" ? "pending" : v.status)}>{v.status}{v.engine ? ` · ${v.engine}` : ""}{v.count !== undefined ? ` · ${v.count} workers` : ""}</Badge>}</li>)}</ul>
              {o.services.database?.vector_search && <p className="mt-2 text-xs text-slate-500">Vector search: {o.services.database.vector_search}</p>}
            </Card>
            <Card title="Providers"><ul className="space-y-1 text-sm">{o.providers.map((p: any) => <li key={p.name} className="flex justify-between"><span>{p.name}</span><Badge tone={p.available ? (p.is_demo ? "amber" : "green") : "slate"}>{p.available ? (p.is_demo ? "demo" : "configured") : "not configured"}</Badge></li>)}</ul></Card>
            <Card title="Workspaces">
              <Table rows={o.workspaces} columns={[{ key: "name", label: "Workspace" }, { key: "members", label: "Members" }, { key: "executions", label: "Runs" }, { key: "tokens", label: "Tokens", render: (w) => fmtNum(w.tokens) }, { key: "cost_usd", label: "Cost", render: (w) => `$${w.cost_usd}` }]} />
            </Card>
          </div>
        )}
      </Async>
      <Card title="Users">
        <Async loading={users.loading} error={users.error} data={users.data}>
          {(rows) => <Table rows={rows} columns={[
            { key: "full_name", label: "Name" }, { key: "email", label: "Email" }, { key: "workspaces", label: "Workspaces" },
            { key: "role", label: "Platform role", render: (u) => <select aria-label={`Role of ${u.email}`} disabled={u.id === user?.id} className="rounded border px-1 text-xs" value={u.role} onChange={(e) => api(`/admin/users/${u.id}`, { method: "PATCH", json: { role: e.target.value } }).then(() => users.reload(true))}><option>user</option><option>admin</option></select> },
            { key: "is_active", label: "Active", render: (u) => <button disabled={u.id === user?.id} onClick={() => api(`/admin/users/${u.id}`, { method: "PATCH", json: { is_active: !u.is_active } }).then(() => users.reload(true))}><Badge tone={u.is_active ? "green" : "slate"}>{u.is_active ? "active" : "disabled"}</Badge></button> },
            { key: "created_at", label: "Joined", render: (u) => fmtDate(u.created_at) },
          ]} />}
        </Async>
      </Card>
      <Card title="Audit log">
        <Async loading={logs.loading} error={logs.error} data={logs.data}>
          {(rows) => <div className="max-h-96 overflow-auto"><Table rows={rows} columns={[
            { key: "created_at", label: "Time", render: (r) => fmtDate(r.created_at) }, { key: "user", label: "User" }, { key: "workspace_id", label: "WS" },
            { key: "action", label: "Action", render: (r) => <code className="text-xs">{r.action}</code> }, { key: "entity", label: "Entity" },
            { key: "details", label: "Details", render: (r) => <code className="block max-w-md truncate text-[11px]">{r.details ? JSON.stringify(r.details) : ""}</code> },
          ]} /></div>}
        </Async>
      </Card>
    </div>
  );
}
