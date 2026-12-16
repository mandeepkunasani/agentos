import { FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Sparkles } from "lucide-react";
import { api, tokens, workspace } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, ErrorBox, Field, inputCls } from "../components/ui";

export default function Register() {
  const [f, setF] = useState({ full_name: "", email: "", password: "", workspace_name: "My Workspace" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { refreshMe } = useAuth();
  const nav = useNavigate();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api<any>("/auth/register", { method: "POST", json: f });
      tokens.save(r.access_token, r.refresh_token);
      workspace.set(null);
      await refreshMe();
      nav("/");
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-slate-50 to-brand-50 p-4">
      <form onSubmit={submit} className="w-full max-w-md space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center gap-3"><div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-600 text-white"><Sparkles className="h-5 w-5" /></div><h1 className="text-lg font-semibold">Create your AgentOS account</h1></div>
        <Field label="Full name"><input className={inputCls} value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} required /></Field>
        <Field label="Email"><input className={inputCls} type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required /></Field>
        <Field label="Password" hint="At least 10 characters with letters and numbers"><input className={inputCls} type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} required /></Field>
        <Field label="Workspace name" hint="You become its owner"><input className={inputCls} value={f.workspace_name} onChange={(e) => setF({ ...f, workspace_name: e.target.value })} required /></Field>
        {err && <ErrorBox error={err} />}
        <Button type="submit" loading={busy} className="w-full">Create account</Button>
        <p className="text-center text-xs text-slate-500">Already registered? <Link to="/login" className="text-brand-700">Sign in</Link></p>
      </form>
    </div>
  );
}
