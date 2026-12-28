"""App previews: planning how to run generated apps, and the start/status/stop flow against a stub runner."""
import json

import httpx
import pytest

from app.db import SessionLocal
from app.models import AppPreview, BackgroundJob, Project
from app.services import jobs, preview, storage
from app.services.preview_plan import make_plan

from .conftest import register

ORIGIN = "https://preview.example.com"


def _pkg(**kw):
    return json.dumps({"name": "x", **kw})


def test_vite_react_with_express_and_postgres():
    files = {
        "frontend/package.json": _pkg(scripts={"build": "vite build"}, dependencies={"react": "18"},
                                      devDependencies={"vite": "5"}),
        "frontend/src/api.js": "export const API = import.meta.env.VITE_API_URL || 'http://localhost:4000';",
        "frontend/.env.example": "VITE_API_URL=http://localhost:4000/api\n",
        "backend/package.json": _pkg(scripts={"start": "node src/index.js", "dev": "nodemon src/index.js"},
                                     dependencies={"express": "4", "pg": "8", "jsonwebtoken": "9"}),
        "backend/src/index.js": "const app=require('express')();app.listen(process.env.PORT);"
                                "const s=process.env.JWT_SECRET;const d=process.env.DATABASE_URL;"
                                "const f=process.env.FRONTEND_URL;const k=process.env.STRIPE_KEY;",
        "backend/.env.example": "JWT_SECRET=changeme\nAPP_NAME=Docs\nSTRIPE_URL=https://api.stripe.com\n",
        "db/migrations/001_init.sql": "create table t(id int);",
        "db/migrations/002_more.sql": "create table u(id int);",
    }
    plan = make_plan(files, ORIGIN)
    assert not plan.problem
    assert (plan.frontend.dir, plan.frontend.kind, plan.frontend.out_dir) == ("frontend", "spa", "dist")
    assert (plan.backend.dir, plan.backend.start) == ("backend", "npm run start")
    assert plan.services == ["postgres"]
    assert plan.migrations == ["db/migrations/001_init.sql", "db/migrations/002_more.sql"]
    env = plan.env
    assert env["JWT_SECRET"] != "changeme" and len(env["JWT_SECRET"]) == 64  # sample secrets are never reused
    assert env["STRIPE_KEY"] and env["APP_NAME"] == "Docs" and "STRIPE_URL" not in env
    assert env["FRONTEND_URL"] == ORIGIN and "DATABASE_URL" not in env  # the runner supplies the database
    assert env["PORT"] == "3000" and env["ASF_STATIC_DIR"] == "/app/frontend/dist"
    assert plan.build_env["VITE_API_URL"] == ORIGIN + "/api"
    assert plan.rewrites["frontend/src/api.js"].endswith(f"|| '{ORIGIN}';")
    build, run = plan.generated[".asf-preview/build.sh"], plan.generated[".asf-preview/run.sh"]
    assert "(cd frontend && npm install" in build and "(cd frontend && npm run build)" in build
    assert "psql \"$DATABASE_URL\"" in run and "001_init.sql" in run and run.strip().endswith("exec node /opt/asf/serve.js")


def test_fastapi_server_with_static_front_end():
    files = {"api/requirements.txt": "fastapi\nsqlalchemy\npsycopg[binary]\n",
             "api/app/main.py": "from fastapi import FastAPI\napi = FastAPI()\n",
             "web/package.json": _pkg(scripts={"build": "react-scripts build"}, dependencies={"react-scripts": "5"})}
    plan = make_plan(files, ORIGIN)
    assert plan.backend.kind == "python" and "uvicorn app.main:api" in plan.backend.start
    assert plan.frontend.out_dir == "build" and plan.services == ["postgres"]


def test_next_app_serves_its_own_pages_and_redis_and_mongo_are_detected():
    files = {"package.json": _pkg(scripts={"build": "next build", "start": "next start"},
                                  dependencies={"next": "14", "mongoose": "8", "ioredis": "5"})}
    plan = make_plan(files, ORIGIN)
    assert plan.backend.kind == "next" and plan.frontend is None
    assert set(plan.services) == {"mongo", "redis"}


def test_server_without_package_json_gets_one_and_admin_console_is_not_chosen():
    files = {"src/server.js": "require('dotenv').config(); const app = require('./app'); app.listen(3000);",
             "src/app.js": "const express = require('express'); const helmet = require('helmet');"
                           "const { Pool } = require('pg'); const x = require('./routes/a'); require('node:fs');"
                           "require('@aws-sdk/client-s3/dist');",
             "src/routes/a.js": "module.exports = {}",
             "web/admin/package.json": _pkg(scripts={"start": "node index.js"}, dependencies={"express": "4"})}
    plan = make_plan(files, ORIGIN)
    assert plan.backend.dir == "" and plan.backend.start == "node src/server.js"
    pkg = json.loads(plan.generated["package.json"])
    assert set(pkg["dependencies"]) == {"dotenv", "express", "helmet", "pg", "@aws-sdk/client-s3"}
    assert any("had no package.json" in n for n in plan.notes)


def test_flutter_only_and_empty_projects_explain_why_there_is_no_preview():
    assert "Flutter" in make_plan({"mobile/pubspec.yaml": "name: a\n", "mobile/lib/main.dart": ""}).problem
    assert "No runnable" in make_plan({"README.md": "hi"}).problem


def test_plain_static_site():
    plan = make_plan({"index.html": "<h1>hi</h1>", "style.css": ""}, ORIGIN)
    assert plan.frontend.kind == "static" and plan.backend is None and plan.env["ASF_STATIC_DIR"] == "/app/"


# --------------------------------------------------------------------------------------------- flow
class StubRunner:
    def __init__(self):
        self.calls, self.state = [], {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer runner-token"
        self.calls.append((request.method, request.url.path))
        key = request.url.path.rsplit("/", 1)[-1]
        if request.method == "POST":
            body = request.read()
            assert b"build.sh" in body or len(body) > 0
            return httpx.Response(202, json={"status": "building", "step": "Installing packages and building"})
        if request.method == "GET":
            return httpx.Response(200, json=self.state.get(key, {"status": "running", "step": "Running",
                                                                 "app_log": "listening"}))
        return httpx.Response(200, json={"ok": True})


@pytest.fixture()
def runner(monkeypatch):
    from app.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "preview_runner_url", "http://runner.test")
    monkeypatch.setattr(s, "preview_runner_token", "runner-token")
    monkeypatch.setattr(s, "preview_public_url", ORIGIN)
    stub = StubRunner()
    monkeypatch.setattr(preview, "_health", {"at": float("inf"), "ok": True})
    monkeypatch.setattr(preview, "_client", lambda key: httpx.Client(
        base_url="http://runner.test", transport=httpx.MockTransport(stub.handler),
        headers={"Authorization": "Bearer runner-token"}))
    return stub


def _run_pending(kind):
    with SessionLocal() as db:
        job = db.query(BackgroundJob).filter_by(kind=kind, status="queued").order_by(BackgroundJob.created_at.desc()).first()
        assert job, f"no {kind} job"
        job.attempts += 1
        jobs.run(db, job)
        db.commit()
        return job.id


def test_preview_flow_start_watch_and_stop(client, runner):
    register(client, "Docs Co", "docs@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Document tracker", "requirement": "Track documents."}).json()["id"]
    r = client.get(f"/api/v1/projects/{pid}/previews/latest")
    assert r.json() == {"enabled": True, "preview": None}
    assert client.post(f"/api/v1/projects/{pid}/previews").status_code == 422  # no files yet
    with SessionLocal() as db:
        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "index.html", "<h1>Docs</h1>")
    r = client.post(f"/api/v1/projects/{pid}/previews")
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "queued" and r.json()["url"] == ""
    _run_pending("preview_start")
    assert ("POST", "/v1/previews") in runner.calls
    _run_pending("preview_watch")
    body = client.get(f"/api/v1/projects/{pid}/previews/latest").json()["preview"]
    assert body["status"] == "running"
    with SessionLocal() as db:
        key = db.get(AppPreview, body["id"]).key
    assert body["url"] == f"{ORIGIN}/__open/{key}" and len(key) == 32
    r = client.delete(f"/api/v1/projects/{pid}/previews/{body['id']}")
    assert r.json()["status"] == "stopped" and r.json()["url"] == ""
    assert ("DELETE", f"/v1/previews/{key}") in runner.calls


def test_failed_preview_keeps_the_log(client, runner):
    register(client, "Broken Co", "broken@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Broken", "requirement": "Anything."}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "index.html", "<h1>x</h1>")
    pv = client.post(f"/api/v1/projects/{pid}/previews").json()
    with SessionLocal() as db:
        key = db.get(AppPreview, pv["id"]).key
    runner.state[key] = {"status": "failed", "error": "The app stopped while starting.",
                         "app_log": "Error: Cannot find module './middleware/errorMiddleware'"}
    _run_pending("preview_start")
    _run_pending("preview_watch")
    body = client.get(f"/api/v1/projects/{pid}/previews/latest").json()["preview"]
    assert body["status"] == "failed" and "errorMiddleware" in body["app_log"] and body["url"] == ""


def test_previews_off_without_a_runner(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "preview_runner_url", "")
    register(client, "Off Co", "off@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Off", "requirement": "Anything."}).json()["id"]
    assert client.get(f"/api/v1/projects/{pid}/previews/latest").json()["enabled"] is False
    r = client.post(f"/api/v1/projects/{pid}/previews")
    assert r.status_code == 422 and "not set up" in r.json()["detail"]


def test_runner_can_check_signatures_only_for_live_previews(client, runner, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "preview_runner_token", "")
    register(client, "Sig Co", "sig@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Sig", "requirement": "Anything."}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "index.html", "<h1>x</h1>")
    pv = client.post(f"/api/v1/projects/{pid}/previews").json()
    with SessionLocal() as db:
        key = db.get(AppPreview, pv["id"]).key
    good = preview.signature(key)
    assert client.post("/api/v1/previews/verify", json={"key": key, "signature": good}).status_code == 200
    assert client.post("/api/v1/previews/verify", json={"key": key, "signature": "0" * 64}).status_code == 403
    other = "b" * 32
    assert client.post("/api/v1/previews/verify", json={"key": other, "signature": preview.signature(other)}).status_code == 403
    client.delete(f"/api/v1/projects/{pid}/previews/{pv['id']}")
    assert client.post("/api/v1/previews/verify", json={"key": key, "signature": good}).status_code == 403


def test_requests_to_the_runner_carry_the_signature_unless_a_token_is_set(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "preview_runner_token", "")
    key = "c" * 32
    assert preview._client(key).headers["authorization"] == f"Signature {preview.signature(key)}"
    monkeypatch.setattr(get_settings(), "preview_runner_token", "shared")
    assert preview._client(key).headers["authorization"] == "Bearer shared"
