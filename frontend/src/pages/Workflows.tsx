import { Link, useNavigate } from "react-router-dom";
import { Copy, GitFork, Plus } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtDate, useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, PageHeader, statusTone } from "../components/ui";

export default function Workflows() {
  const { data, loading, error, reload } = useApi<any[]>("/workflows");
  const { hasRole, user } = useAuth();
  const canEdit = hasRole("owner") || user?.platform_role === "admin";
  const nav = useNavigate();
  return (
    <div>
      <PageHeader title="Workflows" subtitle="Teams of agents connected in a graph: sequential, parallel, supervisor-worker, conditional and human checkpoints."
        actions={canEdit && <Link to="/workflows/new"><Button><Plus className="h-4 w-4" /> New workflow</Button></Link>} />
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(rows) => (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {rows.map((w) => (
              <Card key={w.id} title={<Link to={`/workflows/${w.id}`} className="flex items-center gap-2 hover:underline"><GitFork className="h-4 w-4 text-brand-600" />{w.name}</Link>}
                actions={<>{w.is_demo && <Badge tone="violet">sample</Badge>}<Badge>v{w.version}</Badge></>}>
                <p className="line-clamp-3 text-sm text-slate-600">{w.description}</p>
                <div className="mt-3 flex items-center justify-between text-xs text-slate-500">
                  <span>{w.node_count} nodes · {w.runs} runs {w.last_status && <Badge tone={statusTone(w.last_status)}>{w.last_status}</Badge>}</span>
                  <span className="flex gap-1">
                    {canEdit && <Button size="sm" variant="ghost" title="Duplicate" onClick={async () => { const c = await api<any>(`/workflows/${w.id}/duplicate`, { method: "POST" }); nav(`/workflows/${c.id}`); }}><Copy className="h-3 w-3" /></Button>}
                    <Link to={`/workflows/${w.id}`}><Button size="sm">Open</Button></Link>
                  </span>
                </div>
                <div className="mt-1 text-[11px] text-slate-400">updated {fmtDate(w.updated_at)}</div>
              </Card>
            ))}
          </div>
        )}
      </Async>
    </div>
  );
}
