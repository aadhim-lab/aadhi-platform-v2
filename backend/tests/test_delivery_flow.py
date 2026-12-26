"""End-to-end Scenario A with a deterministic model stub: requirement -> plan -> team -> execution ->
review/correct loop -> QA -> security -> release gates -> package."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Defect, Project, ReleaseRecord, Task
from app.services import orchestrator
from app.worker import run_once
from tests import stub_model
from tests.conftest import register

REQ = ("Build a CRM for a sales team. Sales managers must track leads, contacts and deals in a pipeline. "
       "Users should log in with role based access and MFA. Response time must be under 500ms. "
       "Deploy on our VPS with Docker. Acceptance: managers can view pipeline value per stage.")


def drain(max_steps=200):
    for _ in range(max_steps):
        if not run_once():
            return


def _setup_project(client, org, email):
    register(client, org, email)
    pid = client.post("/api/v1/projects", json={"name": "Acme CRM", "requirement": REQ}).json()["id"]
    a = client.post(f"/api/v1/projects/{pid}/analyse").json()["analysis"]
    assert a["completeness"]["score"] > 50
    if a.get("refining"):  # a model is available: the refinement runs as a background job
        drain(5)
        assert not client.get(f"/api/v1/projects/{pid}").json()["analysis"].get("refining")
    plan = client.post(f"/api/v1/projects/{pid}/plan").json()
    assert plan["tasks"] >= 10
    assert client.post(f"/api/v1/projects/{pid}/start").status_code == 409  # scope not yet approved
    ap = [x for x in client.get("/api/v1/approvals?status=pending").json() if x["project_id"] == pid][0]
    assert client.post(f"/api/v1/approvals/{ap['id']}/decide", json={"decision": "approved"}).status_code == 200
    return pid


def test_without_model_tasks_block_with_clear_reason(client):
    pid = _setup_project(client, "NoModel Org", "nomodel@example.com")
    assert client.post(f"/api/v1/projects/{pid}/start").status_code == 200
    drain(5)
    proj = client.get(f"/api/v1/projects/{pid}").json()
    assert proj["status"] == "blocked"
    g = client.get(f"/api/v1/projects/{pid}/graph").json()
    blocked = [t for t in g["tasks"] if t["status"] == "blocked"]
    assert blocked and "No model provider" in blocked[0]["error"]
    client.post(f"/api/v1/projects/{pid}/cancel")


def test_scenario_a_end_to_end(client, monkeypatch):
    srv, url = stub_model.start()
    try:
        pid = _setup_project(client, "Flow Org", "flow@example.com")
        # the organisation brings its own model (BYOK), as a self-service trial organisation must
        r = client.post("/api/v1/integrations/models", json={"provider": "openai_compatible", "model": "stub", "base_url": url})
        assert r.status_code == 201, r.text
        t = client.post(f"/api/v1/integrations/models/{r.json()['id']}/test").json()
        assert t["ok"] is True, t
        assert client.post(f"/api/v1/projects/{pid}/start").status_code == 200
        drain()
        proj = client.get(f"/api/v1/projects/{pid}").json()
        g = client.get(f"/api/v1/projects/{pid}/graph").json()
        statuses = {t["key"]: t["status"] for t in g["tasks"]}
        assert proj["status"] in ("delivered", "release_blocked"), (proj["status"], statuses)
        assert all(v == "done" for v in statuses.values()), statuses
        # correction loop: the first review requested changes -> a corrective task was created and review re-ran
        assert any(k.startswith("T-FIX") for k in statuses)
        review = next(t for t in g["tasks"] if t["key"] == "T-REVIEW")
        assert review["cycles"] == 1
        with SessionLocal() as db:
            rec = db.scalars(select(ReleaseRecord).where(ReleaseRecord.project_id == pid)).first()
            assert rec and rec.package_artifact_id
            assert db.scalars(select(Defect).where(Defect.project_id == pid, Defect.status == "resolved")).first()
            assert db.get(Project, pid).spent_usd >= 0
        qa = client.get(f"/api/v1/projects/{pid}/qa").json()
        assert qa["test_runs"] and qa["test_runs"][0]["failed"] == 0
        gates = {g["key"]: g["status"] for g in qa["readiness"]["gates"]}
        assert gates["requirements"] == "passed" and gates["build"] == "passed" and gates["review"] == "passed"
        assert client.get(f"/api/v1/projects/{pid}/package").status_code == 200
        files = [f["path"] for f in client.get(f"/api/v1/projects/{pid}/workspace").json()]
        assert "app/main.py" in files and "docs/RUNBOOK.md" in files
        logs = client.get(f"/api/v1/projects/{pid}/logs").json()
        assert any("Correction cycle" in m["content"] for m in logs)
        # deployment requires approval and health verification before it can be called live
        dep = client.post(f"/api/v1/projects/{pid}/deployments", json={"environment": "production"}).json()
        r = client.post(f"/api/v1/projects/{pid}/deployments/{dep['id']}/report", json={"url": "https://example.invalid"})
        assert r.status_code == 409
    finally:
        srv.shutdown()


def test_expired_lease_is_recovered(client):
    pid = _setup_project(client, "Lease Org", "lease@example.com")
    client.post(f"/api/v1/projects/{pid}/start")
    with SessionLocal() as db:
        t = db.scalars(select(Task).where(Task.project_id == pid, Task.status == "ready")).first()
        t.status, t.leased_by = "running", "dead-worker"
        t.lease_until = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
        claimed = orchestrator.claim_next(db)
        assert claimed is not None and claimed.id == t.id and claimed.leased_by != "dead-worker"
        orchestrator.cancel(db, db.get(Project, pid))
        db.commit()


def test_claim_order_lets_a_long_waiting_project_go_first(client):
    """A busy project with low-position tasks must not starve another project's task that has waited longer."""
    a = _setup_project(client, "Fair A", "fair-a@example.com")
    client.post("/api/v1/auth/logout")
    b = _setup_project(client, "Fair B", "fair-b@example.com")
    t_now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        for pid in (a, b):
            db.get(Project, pid).status = "running"
            for t in db.scalars(select(Task).where(Task.project_id == pid)):
                t.status = "pending"
        busy = db.scalars(select(Task).where(Task.project_id == a).order_by(Task.position)).first()
        waiting = db.scalars(select(Task).where(Task.project_id == b).order_by(Task.position.desc())).first()
        busy.status, busy.updated_at = "ready", t_now
        waiting.status, waiting.updated_at = "ready", t_now - timedelta(hours=1)
        db.commit()
        assert busy.position < waiting.position
        claimed = orchestrator.claim_next(db)
        assert claimed.id == waiting.id
