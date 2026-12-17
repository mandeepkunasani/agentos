# AgentOS — Multi-Agent AI Orchestration & Workflow Platform

Create agents, connect them into workflows on a visual canvas, run them on a LangGraph engine with background workers, watch them collaborate live over WebSockets, approve their actions, and evaluate their quality.

> **No API key needed to try it.** Without `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`, agents use the **local demo provider**: deterministic rules that exercise tool calls, routing, structured output and review loops. **It never calls a language model**, every demo answer starts with a "Demo provider output" banner, and the UI says so. Add a key (or point `OPENAI_BASE_URL` at Ollama) to use real models.

## Live demo

| | |
|---|---|
| App | https://agentos-mandeep.netlify.app |
| API | https://agentos-api-ax5m.onrender.com (docs at `/docs`) |
| Demo login | owner@agentos.local / Owner@12345 |

Hosted on free tiers (Netlify + Render + Neon). The API sleeps when idle, so the first request after a break can take about a minute.

## Features

| Area | Included |
|---|---|
| Accounts | Registration (creates your workspace), login, JWT access + rotating refresh tokens, password change, logout everywhere |
| Roles | Platform **admin**; workspace **owner** (agents, workflows, tools, members) and **member** (runs workflows, sees own history) |
| Agent builder | Name, description, role, system instructions, objectives, provider + model, temperature, max tokens, tools + per-tool permissions, memory, max steps, timeout, input/output JSON Schemas. Templates: Researcher, Planner, Coder, Data Analyst, Reviewer, Writer, Supervisor |
| Workflow builder | React Flow canvas: sequential, parallel (fan-out + join), supervisor-worker, conditional routing, human approval, retries, input/output validation; save (versioned), edit, duplicate, run |
| Engine | LangGraph `StateGraph`; execution ID, state, current agent, messages, tool calls/results, duration, tokens and cost, errors and retries, final result; checkpoint replay for pause/resume/recovery; cancellation, timeouts, idempotency keys |
| Tools | web search (Tavily/Brave), document reading, knowledge search, CSV analysis, sandboxed Python, calculator, read-only SQL over permitted datasets, JSON validation, save-to-memory. No shell, no server files |
| Memory | Conversation memory, workflow memory, workspace knowledge base with vector retrieval (pgvector), memory search and deletion, strict workspace separation |
| Human-in-the-loop | Pause, review proposed output, approve with instructions or reject, resume or cancel |
| Monitoring | Dashboard: totals, success/failure, average time, agent usage, workflow activity, tokens and cost, recent errors, trends, tool success rates; live activity feed |
| Evaluation | Expected vs actual similarity, completion rate, required phrases, structured-output validity, reviewer-agent score, duration, tool success rate, human ratings; stored runs and A/B comparison |
| Ops | Docker Compose (Postgres + pgvector, Redis, API, Celery worker, UI), Alembic migration, Prometheus `/metrics`, audit log, rate limits |

Architecture, engine design and security model: [docs/architecture.md](docs/architecture.md).

## Mac setup (Apple Silicon or Intel)

### 1. Prerequisites

Install **Docker Desktop for Mac** (https://www.docker.com/products/docker-desktop/) and give it at least 4 GB of memory under **Settings → Resources**.

### 2. Configure

```bash
cd agentos
cp .env.example .env
python3 -c "import secrets; print('JWT_SECRET=' + secrets.token_urlsafe(48))"   # paste into .env
# Optional: OPENAI_API_KEY=sk-...  and/or  ANTHROPIC_API_KEY=sk-ant-...
# Optional local models with Ollama on your Mac:
#   brew install ollama && ollama serve && ollama pull llama3.1
#   OPENAI_BASE_URL=http://host.docker.internal:11434/v1
#   OPENAI_EXTRA_MODELS=llama3.1        (then choose provider "openai", model "llama3.1" in the agent editor)
```

### 3. Start

```bash
docker compose up -d --build
docker compose logs -f api worker     # wait for "seed complete" (~30 s)
```

Open **http://localhost:5173**. API docs: http://localhost:8000/api/docs.

### Demo accounts (seeded, local only)

| Role | Email | Password |
|---|---|---|
| Workspace owner | owner@agentos.local | Owner@12345 |
| Member | member@agentos.local | Member@12345 |
| Platform admin | admin@agentos.local | Admin@12345 |

Or click **Create an account** to register a new user and workspace.

## The main journey (5 minutes)

1. **Register** (or sign in as the owner). Your workspace is created for you.
2. **Agent library** → "Start from a template" → add a Researcher, Writer and Reviewer (or edit the seeded ones: provider, model, tools, memory, limits, output schema).
3. **Workflows** → open *Research, write & review*: Research → Write → Review → **Approved?** condition (loops back to Write when the reviewer rejects) → **Human sign-off** → End. Click a node to see its configuration. Click **Run** with `{"topic": "earbud returns", "audience": "support"}`.
4. **Execution monitor** shows the graph lighting up node by node, the event timeline (tool calls and results, routing decisions, retries), messages, usage and cost — streamed over WebSockets.
5. The run pauses at **Human sign-off**. Read the draft, add instructions, click **Approve & resume** (or Reject). It finishes from its checkpoint without re-calling earlier agents.
6. Try *Parallel market brief* (Planner → Researcher ‖ Data Analyst → Writer join) and *Supervisor team* (supervisor routes Researcher → Analyst → Coder → FINISH → Writer).
7. **Knowledge & memory**: upload a PDF/Markdown/CSV, search it, inspect and delete memories.
8. **Evaluation centre**: run *Market brief quality*, run it again, compare the two runs; rate executions with stars to feed human ratings.
9. **Overview**, **Usage analytics**, **Workspace settings** (tool permissions, members) and **Admin** (as admin).

## Running without Docker (development)

SQLite, in-process background threads instead of Celery, in-memory pub/sub. No Redis or Postgres needed.

```bash
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

cd ../frontend && npm install && npm run dev    # http://localhost:5173
```

## Tests

```bash
cd backend && source .venv/bin/activate && pytest     # 42 tests
cd frontend && npm test
```

Covered: registration/auth/refresh rotation, role permissions, workspace isolation (agents, workflows, documents, vector search), agent creation/editing/validation, workflow validation (start/end, references, unreachable nodes, unbounded loops, condition defaults, supervisor wiring), sequential and parallel execution with joins, conditional routing loops, supervisor routing, tool permissions (agent + workspace), sandbox policy and limits, read-only SQL, CSV analysis, JSON validation, human approval (approve with instructions, reject, cancel while waiting), cancellation during a run, node-level retries, execution-level recovery from checkpoints, manual retry after a permanent failure, workflow timeouts, output-schema enforcement, input validation, idempotency keys, memory retrieval and deletion, knowledge search, dashboard analytics, evaluation runs and comparison, WebSocket streaming and auth.

Tests run with the demo provider, so they need no keys and are deterministic.

## LLM providers & external services

| Service | Needed? | How |
|---|---|---|
| OpenAI (or any OpenAI-compatible API: Ollama, Groq, LM Studio) | Optional | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| Anthropic | Optional | `ANTHROPIC_API_KEY` |
| Web search tool | Optional | `TAVILY_API_KEY` or `BRAVE_API_KEY`; without one, `web_search` returns a clear "not configured" error (never fake results) |
| Embeddings | Optional | `EMBEDDING_PROVIDER=openai` uses `text-embedding-3-small` (384 dims); default `local` is an offline lexical hashing embedding |

If an agent is set to a provider that isn't configured, its node fails with a clear message — there is no silent fallback to the demo provider. Token counts come from the provider when it reports them; otherwise they are estimated (≈4 characters per token) and marked "estimated". Costs use list prices in `backend/app/providers/base.py`; check them against your provider.

## Project layout

```
agentos/
├── backend/app/
│   ├── engine/        graph.py (validation), runner.py (LangGraph compile + run, replay, HITL, retries)
│   ├── providers/     base (pricing), remote (OpenAI-compatible, Anthropic), demo (local rules)
│   ├── tools/         registry.py (permissioned tools), sandbox.py (restricted Python)
│   ├── services/      knowledge (chunking, embeddings, vector search, memory), evaluation, templates, seed, dispatch
│   ├── api/           auth, agents, workflows (+executions, approvals), knowledge, insights (evaluation, dashboard, usage, admin), ws
│   ├── worker.py      Celery app
│   └── main.py
├── frontend/          React + TS + Vite + Tailwind + React Flow + Recharts
├── docs/architecture.md
├── sample_data/
└── docker-compose.yml
```

## Troubleshooting (Mac)

* **Runs stay "queued"**: the worker isn't running — `docker compose logs worker`.
* **"OpenAI provider not configured"**: add the key to `.env`, then `docker compose up -d` (recreates API and worker).
* **Ollama not reachable from Docker**: use `http://host.docker.internal:11434/v1` and make sure `ollama serve` is running.
* **Port conflicts**: Postgres is on 5434; change left-hand ports in `docker-compose.yml` if needed.
* **Start fresh**: `docker compose down -v`.

## Licence

MIT.
