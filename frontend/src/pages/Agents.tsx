import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Bot, Plus } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useApi } from "../lib/hooks";
import { Async, Badge, Button, Card, ErrorBox, PageHeader } from "../components/ui";

export default function Agents() {
  const { data, loading, error, reload } = useApi<any[]>("/agents");
  const templates = useApi<any>("/agents/templates");
  const { hasRole, user } = useAuth();
  const canEdit = hasRole("owner") || user?.platform_role === "admin";
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const fromTemplate = async (k: string) => { try { const a = await api<any>(`/agents/from-template/${k}`, { method: "POST" }); nav(`/agents/${a.id}`); } catch (e: any) { setErr(e.message); } };
  return (
    <div className="space-y-4">
      <PageHeader title="Agent library" subtitle="Agents combine a role, instructions, a model, tools, memory and limits." actions={canEdit && <Link to="/agents/new"><Button><Plus className="h-4 w-4" /> New agent</Button></Link>} />
      {err && <ErrorBox error={err} />}
      {canEdit && templates.data && (
        <Card title="Start from a template">
          <div className="flex flex-wrap gap-2">{Object.entries(templates.data).map(([k, t]: any) => <Button key={k} size="sm" variant="secondary" onClick={() => fromTemplate(k)}>+ {t.name}</Button>)}</div>
        </Card>
      )}
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(rows) => (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {rows.map((a) => (
              <Link key={a.id} to={`/agents/${a.id}`}>
                <Card className="h-full transition hover:border-brand-500" title={<span className="flex items-center gap-2"><Bot className="h-4 w-4 text-brand-600" />{a.name}</span>} actions={<Badge tone="blue">{a.role}</Badge>}>
                  <p className="line-clamp-2 text-sm text-slate-600">{a.description || "—"}</p>
                  <div className="mt-3 flex flex-wrap gap-1">
                    <Badge tone={a.is_demo_provider ? "amber" : "green"}>{a.provider}/{a.model}</Badge>
                    {a.tools.map((t: string) => <Badge key={t}>{t}</Badge>)}
                    {a.output_schema && <Badge tone="violet">structured output</Badge>}
                  </div>
                  <p className="mt-2 text-[11px] text-slate-400">max {a.max_steps} steps · {a.timeout_s}s timeout · memory: {Object.entries(a.memory_config || {}).filter(([k, v]) => v === true).map(([k]) => k).join(", ") || "none"}</p>
                </Card>
              </Link>
            ))}
          </div>
        )}
      </Async>
    </div>
  );
}
