import asyncio
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .api import agents, auth, insights, knowledge, workflows, ws
from .config import get_settings
from .db import Base, SessionLocal, engine
from .events import broadcaster, redis_listener
from .infra import client_key, rate_limit

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("agentos")
settings = get_settings()


def _seed():
    from .services.seed import seed

    db = SessionLocal()
    try:
        seed(db)
    except Exception:
        log.exception("seeding failed")
    finally:
        db.close()


def _recover_stuck():
    """Executions left 'running' by a crashed process are re-queued; checkpoints make this safe."""
    from sqlalchemy import select

    from .models import Execution
    from .services.dispatch import enqueue

    db = SessionLocal()
    try:
        for e in db.scalars(select(Execution).where(Execution.status.in_(["running", "queued", "cancelling"]))):
            if e.status == "cancelling":
                e.status = "cancelled"
                db.commit()
                continue
            log.info("recovering execution %s", e.id)
            e.status = "queued"
            db.commit()
            enqueue(e.id)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    broadcaster.bind_loop(asyncio.get_running_loop())
    if engine.dialect.name == "sqlite":
        Base.metadata.create_all(engine)
    if settings.seed_on_startup:
        threading.Thread(target=_seed, daemon=True).start()
    if settings.execution_mode == "thread":
        threading.Thread(target=_recover_stuck, daemon=True).start()
    listener = asyncio.create_task(redis_listener())
    yield
    listener.cancel()


app = FastAPI(title="AgentOS API", version="1.0.0", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json",
              description="Multi-agent orchestration platform (LangGraph). The `demo` provider is local rules — it never calls an LLM.")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def limits(request: Request, call_next):
    if request.url.path.startswith("/api") and request.url.path != "/api/health":
        try:
            rate_limit(f"global:{client_key(request)}", settings.rate_limit_per_minute)
        except Exception as e:
            return JSONResponse({"detail": getattr(e, "detail", "Rate limit exceeded")}, status_code=429)
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)  # never leak internals


for r in (auth.router, agents.router, workflows.router, knowledge.router, insights.router):
    app.include_router(r, prefix="/api")
app.include_router(ws.router, prefix="/api")


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok", "service": "agentos-api"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
