import os
import tempfile

os.environ.setdefault("ASF_DATABASE_URL", "postgresql+psycopg://asf:asf@localhost:5432/asf_test")
os.environ["ASF_ARTIFACT_DIR"] = tempfile.mkdtemp(prefix="asf-test-")
os.environ["ASF_BOOTSTRAP_EMAIL"] = "owner@example.com"
os.environ["ASF_BOOTSTRAP_PASSWORD"] = "OwnerPassw0rd!x"
os.environ["ASF_ALLOW_SIGNUP"] = "true"
os.environ["ASF_RATE_LIMIT_AUTH"] = "1000"
os.environ["ASF_SIGNUP_PER_IP_PER_DAY"] = "100000"
os.environ["ASF_MODEL_PROVIDER"] = "none"
os.environ["ASF_ALLOW_PRIVATE_TARGETS"] = "true"  # test stubs listen on 127.0.0.1

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from alembic import command  # noqa: E402
from app.db import engine  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    with engine.begin() as c:
        c.execute(text("drop schema public cascade; create schema public;"))
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    from app import seed

    seed.run()
    yield


@pytest.fixture()
def client():
    from app.main import app

    return TestClient(app)


def login(client, email="owner@example.com", password="OwnerPassw0rd!x"):
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password,
                                                   "accept_terms": True})
    assert r.status_code == 200, r.text
    return r.json()["user"]


def register(client, org, email, password="TenantPassw0rd!1"):
    r = client.post("/api/v1/auth/register", json={"organisation": org, "name": "T", "email": email, "password": password,
                                                   "accept_terms": True})
    assert r.status_code == 201, r.text
    return r.json()["user"]
