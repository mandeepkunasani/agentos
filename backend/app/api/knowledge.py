from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Document, DocumentChunk, Memory
from ..security import Ctx, audit, get_ctx
from ..services import knowledge

router = APIRouter(tags=["knowledge & memory"])
settings = get_settings()
ALLOWED = {".txt", ".md", ".csv", ".json", ".pdf"}


def doc_out(d: Document) -> dict:
    return {"id": d.id, "filename": d.filename, "kind": d.kind, "size_bytes": d.size_bytes, "is_dataset": d.is_dataset, "chunk_count": d.chunk_count,
            "preview": d.text[:400], "created_at": d.created_at.isoformat()}


@router.get("/documents")
def list_docs(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return [doc_out(d) for d in db.scalars(select(Document).where(Document.workspace_id == ctx.ws_id).order_by(Document.id.desc()))]


@router.post("/documents", status_code=201)
async def upload(file: UploadFile = File(...), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    name = Path(file.filename or "file").name
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(415, f"Allowed types: {sorted(ALLOWED)}")
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
    if ext == ".pdf" and not data.startswith(b"%PDF"):
        raise HTTPException(415, "Not a valid PDF")
    try:
        kind, text, raw = knowledge.extract(name, data)
    except UnicodeDecodeError:
        raise HTTPException(415, "Text files must be UTF-8")
    except Exception as e:
        raise HTTPException(422, f"Could not extract text: {type(e).__name__}")
    if not text.strip():
        raise HTTPException(422, "No extractable text found")
    d = Document(workspace_id=ctx.ws_id, filename=name, content_type=file.content_type or "application/octet-stream", kind=kind, size_bytes=len(data),
                 text=text[:2_000_000], raw=raw, is_dataset=kind == "csv", uploaded_by=ctx.user.id)
    db.add(d)
    db.commit()
    knowledge.index_document(db, d)
    audit(db, ctx, "document.upload", f"document:{d.id}", {"file": name, "chunks": d.chunk_count})
    return doc_out(d)


@router.get("/documents/{did}")
def get_doc(did: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = db.get(Document, did)
    if not d or d.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Document not found")
    chunks = [{"idx": c.idx, "text": c.text} for c in db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == did).order_by(DocumentChunk.idx))]
    return {**doc_out(d), "text": d.text[:50000], "chunks": chunks}


@router.delete("/documents/{did}", status_code=204)
def delete_doc(did: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = db.get(Document, did)
    if not d or d.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Document not found")
    db.delete(d)
    db.commit()
    audit(db, ctx, "document.delete", f"document:{did}")


@router.get("/knowledge/search")
def search(q: str = Query(min_length=2, max_length=500), k: int = Query(5, ge=1, le=20), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return {"query": q, "embedding": settings.embedding_provider if settings.embedding_provider != "openai" or settings.openai_api_key else "local",
            "results": knowledge.search_chunks(db, ctx.ws_id, q, k)}


def mem_out(m: Memory) -> dict:
    return {"id": m.id, "scope": m.scope, "agent_id": m.agent_id, "workflow_id": m.workflow_id, "execution_id": m.execution_id, "content": m.content, "meta": m.meta,
            "created_at": m.created_at.isoformat()}


@router.get("/memories")
def memories(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db), q: str | None = None, scope: str | None = None, agent_id: int | None = None,
             workflow_id: int | None = None, limit: int = Query(50, le=200)):
    return [mem_out(m) for m in knowledge.search_memory(db, ctx.ws_id, q, scope, agent_id, workflow_id, k=limit)]


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    scope: str = Field("workflow", pattern="^(workflow|conversation)$")
    workflow_id: int | None = None
    agent_id: int | None = None


@router.post("/memories", status_code=201)
def add_memory(body: MemoryIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = knowledge.add_memory(db, ctx.ws_id, body.scope, body.content, agent_id=body.agent_id, workflow_id=body.workflow_id, meta={"source": "manual", "by": ctx.user.email})
    return mem_out(m)


@router.delete("/memories/{mid}", status_code=204)
def delete_memory(mid: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = db.get(Memory, mid)
    if not m or m.workspace_id != ctx.ws_id:
        raise HTTPException(404, "Memory not found")
    db.delete(m)
    db.commit()
    audit(db, ctx, "memory.delete", f"memory:{mid}")


@router.delete("/memories")
def clear_memories(scope: str | None = None, agent_id: int | None = None, workflow_id: int | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_owner()
    q = db.query(Memory).filter(Memory.workspace_id == ctx.ws_id)
    if scope:
        q = q.filter(Memory.scope == scope)
    if agent_id:
        q = q.filter(Memory.agent_id == agent_id)
    if workflow_id:
        q = q.filter(Memory.workflow_id == workflow_id)
    n = q.delete()
    db.commit()
    audit(db, ctx, "memory.clear", None, {"scope": scope, "agent_id": agent_id, "workflow_id": workflow_id, "deleted": n})
    return {"deleted": n}
