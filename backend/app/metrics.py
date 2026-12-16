from prometheus_client import Counter, Gauge, Histogram

EXECUTIONS = Counter("agentos_executions_total", "Workflow executions finished", ["status"])
NODE_LATENCY = Histogram("agentos_agent_node_seconds", "Agent node duration", buckets=(0.05, 0.1, 0.5, 1, 2, 5, 10, 30, 60, 120))
LLM_TOKENS = Counter("agentos_llm_tokens_total", "LLM tokens", ["provider", "direction"])
TOOL_CALLS = Counter("agentos_tool_calls_total", "Tool calls", ["tool", "ok"])
WS_CLIENTS = Gauge("agentos_ws_clients", "Connected WebSocket clients")
