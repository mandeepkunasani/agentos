"""WebSocket: live execution events.

  /api/ws?token=<access>&execution_id=<id>&since=<seq>   one execution (backlog + live)
  /api/ws?token=<access>                                    every execution event in your workspace
"""
import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from ..db import SessionLocal
from ..events import broadcaster
from ..metrics import WS_CLIENTS
from ..models import Execution, ExecutionEvent, Membership
from ..security import user_from_token

router = APIRouter()


@router.websocket("/ws")
async def ws(websocket: WebSocket, token: str, execution_id: str | None = None, since: int = 0, workspace_id: int | None = None):
    db = SessionLocal()
    try:
        try:
            user = user_from_token(db, token)
        except Exception:
            await websocket.close(code=4401)
            return
        memberships = {m.workspace_id: m.role for m in db.scalars(select(Membership).where(Membership.user_id == user.id))}
        backlog = []
        if execution_id:
            ex = db.get(Execution, execution_id)
            role = memberships.get(ex.workspace_id) if ex else None
            if not ex or (role is None and user.role != "admin") or (role == "member" and ex.created_by != user.id):
                await websocket.close(code=4404)
                return
            ws_id = ex.workspace_id
            backlog = [{"execution_id": ex.id, "workspace_id": ws_id, "seq": e.seq, "type": e.type, "node_id": e.node_id, "agent_id": e.agent_id, "payload": e.payload,
                        "created_at": e.created_at.isoformat(), "backlog": True}
                       for e in db.scalars(select(ExecutionEvent).where(ExecutionEvent.execution_id == ex.id, ExecutionEvent.seq > since).order_by(ExecutionEvent.seq))]
        else:
            ws_id = workspace_id or (next(iter(memberships)) if memberships else None)
            if ws_id not in memberships and user.role != "admin":
                await websocket.close(code=4403)
                return
    finally:
        db.close()

    await websocket.accept()
    q = broadcaster.subscribe()
    WS_CLIENTS.inc()
    try:
        await websocket.send_text(json.dumps({"type": "hello", "workspace_id": ws_id, "execution_id": execution_id}))
        for ev in backlog:
            await websocket.send_text(json.dumps(ev, default=str))
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=20)
            except asyncio.TimeoutError:
                await websocket.send_text(json.dumps({"type": "ping"}))
                continue
            if ev.get("workspace_id") != ws_id or (execution_id and ev.get("execution_id") != execution_id):
                continue
            await websocket.send_text(json.dumps(ev, default=str))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        broadcaster.unsubscribe(q)
        WS_CLIENTS.dec()
