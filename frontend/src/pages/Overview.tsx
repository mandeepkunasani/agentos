import { useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtDate, fmtMs, fmtNum, useApi } from "../lib/hooks";
import { useExecutionEvents } from "../lib/live";
import { Async, Badge, Card, DemoBanner, Empty, inputCls, PageHeader, Stat, statusTone } from "../components/ui";

export default function Overview() {
  const [days, setDays] = useState(14);
  const { data, loading, error, reload } = useApi<any>(`/dashboard?days=${days}`);
  const live = useExecutionEvents(null, (e) => { if (e.type.startsWith("execution_")) reload(true); });
  const recent = live.events.filter((e) => ["execution_started", "node_started", "tool_call", "approval_requested", "execution_succeeded", "execution_failed"].includes(e.type)).slice(-12).reverse();
  return (
    <div>
      <PageHeader title="Overview" subtitle="Executions, agents, tokens and cost across this workspace."
        actions={<select aria-label="Window" className={inputCls + " w-32"} value={days} onChange={(e) => setDays(Number(e.target.value))}>{[1, 7, 14, 30, 90].map((d) => <option key={d} value={d}>Last {d}d</option>)}</select>} />
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(d) => (
          <div className="space-y-6">
            {!d.providers.some((p: any) => p.available && !p.is_demo) && (
              <DemoBanner>No LLM API key is configured, so agents use the <b>local demo provider</b>: deterministic rules, no model is called, and every demo answer is labelled. Add OPENAI_API_KEY or ANTHROPIC_API_KEY to use real models.</DemoBanner>
            )}
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
              <Stat label="Executions" value={d.totals.executions} />
              <Stat label="Succeeded" value={d.totals.succeeded} tone="good" />
              <Stat label="Failed" value={d.totals.failed} tone={d.totals.failed ? "bad" : "default"} />
              <Stat label="Waiting approval" value={d.totals.waiting_approval} tone={d.totals.waiting_approval ? "warn" : "default"} />
              <Stat label="Running" value={d.totals.running} />
              <Stat label="Avg duration" value={fmtMs(d.totals.avg_duration_ms)} />
              <Stat label="Tokens" value={fmtNum(d.totals.tokens)} hint={d.totals.estimated_usage_share ? `${Math.round(d.totals.estimated_usage_share * 100)}% estimated` : undefined} />
              <Stat label="Est. cost" value={`$${d.totals.cost_usd.toFixed(4)}`} />
            </div>
            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Execution trend" className="lg:col-span-2">
                {d.trend.length === 0 ? <Empty title="No executions in this window" hint="Run a workflow from the Workflows page." /> : (
                  <div className="h-64"><ResponsiveContainer><BarChart data={d.trend}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="day" fontSize={11} /><YAxis fontSize={11} allowDecimals={false} /><Tooltip /><Legend />
                    <Bar dataKey="succeeded" stackId="a" fill="#10b981" /><Bar dataKey="failed" stackId="a" fill="#ef4444" /><Bar dataKey="other" stackId="a" fill="#94a3b8" name="other (running/paused/cancelled)" />
                  </BarChart></ResponsiveContainer></div>
                )}
              </Card>
              <Card title="Live activity" actions={<Badge tone={live.connected ? "green" : "slate"}>{live.connected ? "WebSocket live" : "connecting"}</Badge>}>
                {recent.length === 0 ? <p className="py-8 text-center text-xs text-slate-500">Events stream here as agents work.</p> : (
                  <ul className="space-y-1.5 text-xs">{recent.map((e, i) => (
                    <li key={i} className="flex items-center gap-2"><Badge tone={statusTone(e.type.replace("execution_", ""))}>{e.type.replace("_", " ")}</Badge>
                      <Link className="truncate text-brand-700" to={`/executions/${e.execution_id}`}>{e.payload?.label || e.payload?.tool || e.payload?.workflow || e.execution_id.slice(0, 8)}</Link></li>))}</ul>
                )}
              </Card>
            </div>
            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Agent usage (LLM calls)">
                {d.agent_usage.length === 0 ? <Empty title="No agent calls yet" /> : <div className="h-60"><ResponsiveContainer><BarChart data={d.agent_usage} layout="vertical"><XAxis type="number" fontSize={11} /><YAxis type="category" dataKey="agent" width={110} fontSize={11} /><Tooltip /><Bar dataKey="calls" fill="#6366f1" /></BarChart></ResponsiveContainer></div>}
              </Card>
              <Card title="Token consumption by day">
                <div className="h-60"><ResponsiveContainer><LineChart data={d.trend}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="day" fontSize={11} /><YAxis fontSize={11} /><Tooltip /><Line dataKey="tokens" stroke="#6366f1" strokeWidth={2} /></LineChart></ResponsiveContainer></div>
              </Card>
              <Card title="Tool success rate">
                <ul className="space-y-1 text-sm">{d.tool_usage.map((t: any) => (
                  <li key={t.tool} className="flex justify-between"><code className="text-xs">{t.tool}</code><span className="text-xs">{t.ok}/{t.calls} <Badge tone={t.success_rate >= 0.9 ? "green" : t.success_rate >= 0.5 ? "amber" : "red"}>{Math.round((t.success_rate || 0) * 100)}%</Badge></span></li>))}</ul>
                {d.tool_usage.length === 0 && <Empty title="No tool calls yet" />}
              </Card>
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="Workflow activity">
                <ul className="space-y-1 text-sm">{d.workflow_activity.map((w: any) => <li key={w.workflow} className="flex justify-between"><span>{w.workflow}</span><Badge>{w.executions} runs</Badge></li>)}</ul>
                {d.workflow_activity.length === 0 && <Empty title="No workflow runs" />}
              </Card>
              <Card title="Recent errors">
                {d.recent_errors.length === 0 ? <Empty title="No errors" /> : (
                  <ul className="space-y-2 text-xs">{d.recent_errors.map((e: any) => (
                    <li key={e.execution_id} className="rounded border border-rose-100 bg-rose-50/50 p-2"><Link className="font-medium text-brand-700" to={`/executions/${e.execution_id}`}>{e.workflow}</Link> <Badge tone="red">{e.status}</Badge> <span className="text-slate-400">{fmtDate(e.at)}</span><div className="mt-1 text-rose-800">{e.error}</div></li>))}</ul>
                )}
              </Card>
            </div>
          </div>
        )}
      </Async>
    </div>
  );
}
