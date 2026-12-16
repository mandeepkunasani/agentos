"""Workspace knowledge base and memory: extraction, chunking, embeddings, vector retrieval.

Embeddings: `local` = feature-hashing of words and bigrams (lexical similarity, offline, labelled as
such) or `openai` (text-embedding-3-small at 384 dims). Retrieval uses pgvector cosine distance on
PostgreSQL and an equivalent in-Python cosine on SQLite. Every query is filtered by workspace.
"""
import hashlib
import io
import json
import math
import re

import httpx
import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Document, DocumentChunk, Memory

settings = get_settings()
DIM = settings.embedding_dim
WORD = re.compile(r"[a-z0-9]{2,}")


def embed_local(text: str) -> list[float]:
    v = np.zeros(DIM, dtype=np.float32)
    toks = WORD.findall(text.lower())
    feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
    for f in feats:
        h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
        v[h % DIM] += 1.0 if (h >> 63) & 1 else -1.0
    n = float(np.linalg.norm(v))
    return (v / n).tolist() if n else v.tolist()


def embed(texts: list[str]) -> list[list[float]]:
    if settings.embedding_provider == "openai" and settings.openai_api_key:
        r = httpx.post(f"{settings.openai_base_url.rstrip('/')}/embeddings", json={"model": "text-embedding-3-small", "input": texts, "dimensions": DIM},
                       headers={"Authorization": f"Bearer {settings.openai_api_key}"}, timeout=60)
        r.raise_for_status()
        return [d["embedding"] for d in r.json()["data"]]
    return [embed_local(t) for t in texts]


def chunk(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= size:
        return [text] if text else []
    paras, out, cur = text.split("\n\n"), [], ""
    for p in paras:
        if len(cur) + len(p) + 2 <= size:
            cur = f"{cur}\n\n{p}" if cur else p
            continue
        if cur:
            out.append(cur)
        while len(p) > size:
            out.append(p[:size])
            p = p[size - overlap:]
        cur = (out[-1][-overlap:] + "\n\n" + p) if out and overlap else p
    if cur:
        out.append(cur)
    return out


def extract(filename: str, data: bytes) -> tuple[str, str, str | None]:
    """Return (kind, text_for_retrieval, raw_csv_or_None)."""
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "pdf", "\n\n".join((p.extract_text() or "") for p in reader.pages[:200]), None
    text = data.decode("utf-8")
    if name.endswith(".csv"):
        df = pd.read_csv(io.StringIO(text), nrows=200000)
        summary = f"Dataset {filename}: {len(df)} rows, columns: {', '.join(f'{c} ({t})' for c, t in df.dtypes.astype(str).items())}.\n\n" + df.head(20).to_csv(index=False)
        return "csv", summary, text
    if name.endswith(".json"):
        return "json", json.dumps(json.loads(text), indent=1)[:500000], None
    return ("markdown" if name.endswith(".md") else "text"), text, None


def index_document(db: Session, doc: Document):
    db.query(DocumentChunk).filter(DocumentChunk.document_id == doc.id).delete()
    parts = chunk(doc.text)
    vecs = embed(parts) if parts else []
    for i, (t, v) in enumerate(zip(parts, vecs)):
        db.add(DocumentChunk(document_id=doc.id, workspace_id=doc.workspace_id, idx=i, text=t, embedding=v))
    doc.chunk_count = len(parts)
    db.commit()


def _cosine_rank(rows, q: list[float], k: int):
    qv = np.array(q)
    scored = []
    for r in rows:
        if r.embedding is None:
            continue
        e = np.array(r.embedding)
        denom = (np.linalg.norm(e) * np.linalg.norm(qv)) or 1.0
        scored.append((float(e @ qv / denom), r))
    scored.sort(key=lambda x: -x[0])
    return scored[:k]


def search_chunks(db: Session, ws_id: int, query: str, k: int = 4) -> list[dict]:
    q = embed([query])[0]
    if db.bind.dialect.name == "postgresql":
        dist = DocumentChunk.embedding.cosine_distance(q)
        rows = db.execute(select(DocumentChunk, dist.label("d")).where(DocumentChunk.workspace_id == ws_id).order_by(dist).limit(k)).all()
        ranked = [(1 - float(d), c) for c, d in rows]
    else:
        ranked = _cosine_rank(list(db.scalars(select(DocumentChunk).where(DocumentChunk.workspace_id == ws_id))), q, k)
    names = {d.id: d.filename for d in db.scalars(select(Document).where(Document.id.in_([c.document_id for _, c in ranked])))} if ranked else {}
    return [{"score": round(s, 4), "document_id": c.document_id, "document": names.get(c.document_id), "chunk": c.idx, "text": c.text} for s, c in ranked]


def add_memory(db: Session, ws_id: int, scope: str, content: str, agent_id=None, workflow_id=None, execution_id=None, meta=None) -> Memory:
    m = Memory(workspace_id=ws_id, scope=scope, content=content[:8000], agent_id=agent_id, workflow_id=workflow_id, execution_id=execution_id, meta=meta or {}, embedding=embed([content[:4000]])[0])
    db.add(m)
    db.commit()
    return m


def search_memory(db: Session, ws_id: int, query: str | None = None, scope: str | None = None, agent_id=None, workflow_id=None, k: int = 5) -> list[Memory]:
    q = select(Memory).where(Memory.workspace_id == ws_id)
    if scope:
        q = q.where(Memory.scope == scope)
    if agent_id:
        q = q.where(Memory.agent_id == agent_id)
    if workflow_id:
        q = q.where(Memory.workflow_id == workflow_id)
    if not query:
        return list(db.scalars(q.order_by(Memory.created_at.desc()).limit(k)))
    qv = embed([query])[0]
    if db.bind.dialect.name == "postgresql":
        return list(db.scalars(q.order_by(Memory.embedding.cosine_distance(qv)).limit(k)))
    return [m for _, m in _cosine_rank(list(db.scalars(q)), qv, k)]
