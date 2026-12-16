import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="agentos-test-")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "SEED_ON_STARTUP": "false",
    "SEED_EXECUTIONS": "false",
    "EXECUTION_MODE": "inline",
    "REDIS_URL": "",
    "JWT_SECRET": "test-secret",
    "OPENAI_API_KEY": "",
    "ANTHROPIC_API_KEY": "",
    "TAVILY_API_KEY": "",
    "BRAVE_API_KEY": "",
    "RATE_LIMIT_PER_MINUTE": "100000",
    "AUTH_RATE_LIMIT_PER_MINUTE": "100000",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def seeded():
    Base.metadata.create_all(engine)
    from app.services.seed import seed

    db = SessionLocal()
    seed(db, run_executions=False)
    db.close()
    yield


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email, pw):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def owner_h(client):
    return login(client, "owner@agentos.local", "Owner@12345")


@pytest.fixture(scope="session")
def member_h(client):
    return login(client, "member@agentos.local", "Member@12345")


@pytest.fixture(scope="session")
def admin_h(client):
    return login(client, "admin@agentos.local", "Admin@12345")


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture(scope="session")
def wf_ids(client, owner_h):
    return {w["name"]: w["id"] for w in client.get("/api/workflows", headers=owner_h).json()}


@pytest.fixture(scope="session")
def agent_ids(client, owner_h):
    return {a["template_key"]: a["id"] for a in client.get("/api/agents", headers=owner_h).json()}
