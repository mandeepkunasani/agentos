# AgentOS architecture

## Components

```mermaid
flowchart LR
  UI[React + React Flow UI] -- REST --> API[FastAPI]
  UI <-- WebSocket events --> API
  API --> PG[(PostgreSQL + pgvector)]
  API -- enqueue --> R[(Redis broker)]
  R --> W[Celery workers]
  W --> ENG[LangGraph engine]
  ENG --> P{LLM providers}
  P --> OAI[OpenAI-compatible<br/>OpenAI · Ollama · Groq]
  P --> ANT[Anthropic]
  P --> DEMO[Local demo provider<br/>no LLM, labelled]
  ENG --> T[Tool registry<br/>permission-checked]
  T --> KB[(Knowledge base<br/>vector search)]
  T --> SBX[Python sandbox<br/>subprocess + rlimits]
  T --> SQL[Read-only SQL over<br/>permitted CSV datasets]
  T --> WEB[Web search<br/>Tavily / Brave]
  ENG -- events --> PG
  ENG -- pub/sub --> R --> API
```

## Execution lifecycle

```mermaid
stateDiagram-v2
  [*] --> queued: POST /workflows/{id}/execute (input validated, idempotency key)
  queued --> running: worker picks up
  running --> waiting_approval: Human approval node
  waiting_approval --> queued: approve (instructions) / reject
  running --> succeeded
  running --> failed: node error after retries / rejected
  running --> cancelling: user cancels
  cancelling --> cancelled: next checkpoint
  running --> timed_out: workflow deadline
  failed --> queued: retry from checkpoint
  timed_out --> queued: retry from checkpoint
```

## How the engine maps a graph to LangGraph

| Graph element | LangGraph construct |
|---|---|
| Start / Agent / Approval / End node | `add_node` |
| Several plain edges out of one node | parallel branches in the same superstep |
| Node with `wait_for_all` | `add_edge([a, b], node)` — joins branches |
| Condition node | `add_conditional_edges` routing on labelled branches (first matching rule, else default; `max_visits` bounds loops) |
| Supervisor node | `add_conditional_edges` to workers / `FINISH`; workers edge back |
| Workflow `max_steps` | `recursion_limit` |

State (`TypedDict` with reducers): `input`, `outputs` (merged per node), `route` (router decisions), `last`, `trail`, `instructions` (from approvals).

### Durability: deterministic replay

Each node result is checkpointed in `executions.state.cache` under `node_id#visit`. Pausing for approval, retrying after a failure, or resuming after a worker crash re-runs the graph from the start; cached nodes return their stored result immediately, without calling the LLM or tools again. Routing only depends on these outputs, so the replay follows the same path and continues at the first un-cached node. Celery runs with `acks_late` + `reject_on_worker_lost`, and the thread runner re-queues stuck executions on startup.

### Agent loop (per agent node)

1. System prompt = instructions + role + objectives + conversation memory + workflow memory + knowledge-base excerpts (RAG).
2. User prompt = node instruction (with `{field}` / `{outputs.node}` placeholders) + workflow input + other agents' outputs + reviewer feedback + human instructions (+ output schema).
3. Up to `max_steps` turns: call provider (retry on 429/5xx with backoff) → run requested tools after permission checks → feed results back.
4. Validate structured output against the agent's JSON Schema; ask for a fix up to twice.
5. Record messages, tool calls, usage (tokens, cost; estimated when the provider doesn't report it) and save conversation memory.

## Data model

users, refresh_tokens, workspaces, memberships, agents, workflows, workflow_versions, executions, execution_events, messages, approvals, documents, document_chunks (vector), memories (vector), evaluations, evaluation_runs, human_ratings, usage_records, audit_logs.

## Security

* bcrypt passwords; JWT access tokens + rotating refresh tokens (revoked on logout and password change).
* Platform role (admin/user) + workspace role (owner/member). Members run workflows and see only their own executions; owners manage agents, workflows, tools and members.
* Every query is scoped to the workspace from `X-Workspace-Id` after a membership check — including vector search and memory.
* Tools: workspace allow-list + agent allow-list + per-agent dataset permissions. No shell tool; documents are the only readable "files".
* Python sandbox: AST policy (import allow-list, no dunder access, no `open/exec/eval/getattr`), separate `python -I -S` process, empty env, temp dir, CPU/memory/file/FD rlimits, timeout, unprivileged `sandbox` user in Docker. This is defence in depth for snippets, not a multi-tenant VM boundary.
* SQL tool: SQLite authorizer allows only SELECT/READ/FUNCTION; single statement; time limit.
* Uploads: type allow-list, size limit, PDF magic check, UTF-8 check. Rate limits (Redis). Audit log. Generic 500 messages.
