import { useEffect, useRef, useState } from "react";
import { tokens, workspace } from "./api";

export type LiveEvent = { execution_id: string; seq: number; type: string; node_id?: string | null; agent_id?: number | null; payload: any; status?: string; created_at?: string; backlog?: boolean };

/** WebSocket subscription to execution events (one execution, or the whole workspace). Reconnects with backoff. */
export function useExecutionEvents(executionId?: string | null, onEvent?: (e: LiveEvent) => void) {
  const [connected, setConnected] = useState(false);
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const lastSeq = useRef(0);
  const cb = useRef(onEvent);
  cb.current = onEvent;

  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setEvents([]);
    lastSeq.current = 0;
    const connect = () => {
      if (!tokens.access || closed) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const params = new URLSearchParams({ token: tokens.access });
      if (executionId) { params.set("execution_id", executionId); params.set("since", String(lastSeq.current)); }
      else if (workspace.get()) params.set("workspace_id", workspace.get()!);
      ws = new WebSocket(`${proto}://${location.host}/api/ws?${params}`);
      ws.onopen = () => { setConnected(true); retry = 0; };
      ws.onmessage = (m) => {
        const e = JSON.parse(m.data);
        if (e.type === "hello" || e.type === "ping") return;
        if (executionId && e.seq && e.seq <= lastSeq.current) return;
        if (executionId && e.seq) lastSeq.current = e.seq;
        setEvents((prev) => [...prev, e].slice(-500));
        cb.current?.(e);
      };
      ws.onclose = () => {
        setConnected(false);
        if (closed) return;
        retry = Math.min(retry + 1, 5);
        timer = setTimeout(connect, 800 * 2 ** retry);
      };
    };
    connect();
    return () => { closed = true; ws?.close(); if (timer) clearTimeout(timer); };
  }, [executionId]);

  return { connected, events };
}
