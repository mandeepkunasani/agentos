import "./lib/backend";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { Activity, Bot, BookOpen, CheckSquare, FlaskConical, GitFork, History, LayoutDashboard, Settings, Shield, Sparkles, Wallet } from "lucide-react";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import { workspace } from "./lib/api";
import { NavGroup, Shell } from "./components/Shell";
import { LoginPage } from "./components/LoginPage";
import Register from "./pages/Register";
import Overview from "./pages/Overview";
import Agents from "./pages/Agents";
import AgentEditor from "./pages/AgentEditor";
import Workflows from "./pages/Workflows";
import WorkflowEditor from "./pages/WorkflowEditor";
import ExecutionMonitor from "./pages/ExecutionMonitor";
import RunHistory from "./pages/RunHistory";
import Approvals from "./pages/Approvals";
import Knowledge from "./pages/Knowledge";
import Evaluations from "./pages/Evaluations";
import Usage from "./pages/Usage";
import WorkspaceSettings from "./pages/WorkspaceSettings";
import Admin from "./pages/Admin";

const groups: NavGroup[] = [
  { items: [{ to: "/", label: "Overview", icon: <LayoutDashboard /> }] },
  { title: "Build", items: [
    { to: "/agents", label: "Agent library", icon: <Bot /> },
    { to: "/workflows", label: "Workflows", icon: <GitFork /> },
    { to: "/knowledge", label: "Knowledge & memory", icon: <BookOpen /> },
  ] },
  { title: "Run", items: [
    { to: "/runs", label: "Run history", icon: <History /> },
    { to: "/approvals", label: "Approvals", icon: <CheckSquare /> },
    { to: "/evaluations", label: "Evaluation centre", icon: <FlaskConical /> },
  ] },
  { title: "Manage", items: [
    { to: "/usage", label: "Usage analytics", icon: <Wallet />, roles: ["owner"] },
    { to: "/settings", label: "Workspace settings", icon: <Settings /> },
    { to: "/admin", label: "Admin", icon: <Shield />, roles: ["admin"] },
  ] },
];

function WorkspaceSwitcher() {
  const { user } = useAuth();
  if (!user?.workspaces?.length) return null;
  if (user.workspaces.length === 1) return <span className="text-xs text-slate-500">{user.workspaces[0].name}</span>;
  return (
    <select aria-label="Workspace" className="rounded-lg border border-slate-300 px-2 py-1 text-xs" value={user.workspace_id ?? ""} onChange={(e) => { workspace.set(Number(e.target.value)); window.location.href = "/"; }}>
      {user.workspaces.map((w: any) => <option key={w.id} value={w.id}>{w.name} ({w.role})</option>)}
    </select>
  );
}

/** Platform admins see the Admin entry regardless of workspace role. */
function AppShell() {
  const { user } = useAuth();
  const g = groups.map((grp) => ({ ...grp, items: grp.items.map((i) => (i.to === "/admin" && user?.platform_role === "admin" ? { ...i, roles: undefined } : i)) }));
  return <Shell appName="AgentOS" tagline="Multi-agent orchestration" logo={<Sparkles className="h-4 w-4" />} groups={g} headerExtra={<WorkspaceSwitcher />} footer={<><Activity className="inline h-3 w-3" /> LangGraph engine</>} />;
}

const demo = [
  { email: "owner@agentos.local", password: "Owner@12345", role: "Workspace owner" },
  { email: "member@agentos.local", password: "Member@12345", role: "Member" },
  { email: "admin@agentos.local", password: "Admin@12345", role: "Platform admin" },
];

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage appName="AgentOS" tagline="Build, run and evaluate teams of AI agents" logo={<Sparkles className="h-5 w-5" />} demoAccounts={demo}
            extra={<p className="text-center text-xs text-slate-500">New here? <Link to="/register" className="text-brand-700 hover:underline">Create an account</Link></p>} />} />
          <Route path="/register" element={<Register />} />
          <Route element={<AppShell />}>
            <Route index element={<Overview />} />
            <Route path="agents" element={<Agents />} />
            <Route path="agents/new" element={<AgentEditor />} />
            <Route path="agents/:id" element={<AgentEditor />} />
            <Route path="workflows" element={<Workflows />} />
            <Route path="workflows/new" element={<WorkflowEditor />} />
            <Route path="workflows/:id" element={<WorkflowEditor />} />
            <Route path="executions/:id" element={<ExecutionMonitor />} />
            <Route path="runs" element={<RunHistory />} />
            <Route path="approvals" element={<Approvals />} />
            <Route path="knowledge" element={<Knowledge />} />
            <Route path="evaluations" element={<Evaluations />} />
            <Route path="usage" element={<Usage />} />
            <Route path="settings" element={<WorkspaceSettings />} />
            <Route path="admin" element={<Admin />} />
          </Route>
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  </React.StrictMode>
);
