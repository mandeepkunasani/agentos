import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtNum, useApi } from "../lib/hooks";
import { Async, Card, DemoBanner, inputCls, PageHeader, Stat, Table } from "../components/ui";

export default function Usage() {
  const [days, setDays] = useState(30);
  const { data, loading, error, reload } = useApi<any>(`/usage?days=${days}`);
  return (
    <div>
      <PageHeader title="Usage analytics" subtitle="LLM calls, tokens and estimated cost by model, day and agent."
        actions={<select aria-label="Window" className={inputCls + " w-32"} value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90, 365].map((d) => <option key={d} value={d}>Last {d}d</option>)}</select>} />
      <Async loading={loading} error={error} data={data} onRetry={reload}>
        {(u) => (
          <div className="space-y-4">
            <DemoBanner>{u.note}</DemoBanner>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
              <Stat label="LLM calls" value={fmtNum(u.calls)} hint={`${u.estimated_calls} with estimated tokens`} />
              <Stat label="Tokens in" value={fmtNum(u.tokens_in)} /><Stat label="Tokens out" value={fmtNum(u.tokens_out)} />
              <Stat label="Est. cost" value={`$${u.cost_usd.toFixed(4)}`} /><Stat label="Models used" value={u.by_model.length} />
            </div>
            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="Tokens per day"><div className="h-64"><ResponsiveContainer><LineChart data={u.by_day}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="day" fontSize={11} /><YAxis fontSize={11} /><Tooltip /><Line dataKey="tokens" stroke="#6366f1" strokeWidth={2} /></LineChart></ResponsiveContainer></div></Card>
              <Card title="Calls by agent"><div className="h-64"><ResponsiveContainer><BarChart data={u.by_agent}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="agent" fontSize={10} /><YAxis fontSize={11} /><Tooltip /><Bar dataKey="calls" fill="#10b981" /></BarChart></ResponsiveContainer></div></Card>
            </div>
            <Card title="By model">
              <Table rows={u.by_model.map((m: any) => ({ ...m, id: m.model }))} columns={[
                { key: "model", label: "Provider / model" }, { key: "calls", label: "Calls" }, { key: "tokens_in", label: "Tokens in", render: (m) => fmtNum(m.tokens_in) },
                { key: "tokens_out", label: "Tokens out", render: (m) => fmtNum(m.tokens_out) }, { key: "cost_usd", label: "Est. cost", render: (m) => `$${m.cost_usd.toFixed(5)}` },
              ]} />
            </Card>
          </div>
        )}
      </Async>
    </div>
  );
}
