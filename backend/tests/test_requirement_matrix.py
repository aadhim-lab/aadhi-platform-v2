"""Turnaround tests: every delivery type and requirement shape, run end to end through the real API, planner,
orchestrator, agent runtime, scanners, release gates, GitHub adapter and background jobs.

Only the two external services are replaced: the AI model (deterministic OpenAI-compatible stub) and GitHub
(in-memory REST fake). Both are reached over real HTTP through the production adapters.
"""
import io
import zipfile

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import AgentAssignment, Deployment, Project, PullRequest
from app.services import github as github_mod
from app.worker import run_once
from tests import stub_github, stub_model
from tests.conftest import register


def drain(max_steps=400):
    for _ in range(max_steps):
        if not run_once():
            return


def analyse(client, pid) -> dict:
    """Analyse, and when a model refinement is queued, run it so planning sees the final analysis."""
    r = client.post(f"/api/v1/projects/{pid}/analyse")
    assert r.status_code == 200, r.text
    if r.json()["analysis"].get("refining"):
        drain(5)
    a = client.get(f"/api/v1/projects/{pid}").json()["analysis"]
    assert not a.get("refining")
    return a


@pytest.fixture()
def stubs(monkeypatch):
    model_srv, model_url = stub_model.start()
    gh_srv, gh_url = stub_github.start()
    monkeypatch.setattr(github_mod, "API", gh_url)
    stub_model.STATE["reviews"] = 0
    stub_github.reset()
    yield model_url
    model_srv.shutdown()
    gh_srv.shutdown()


def _org(client, name, email, model_url):
    register(client, name, email)
    r = client.post("/api/v1/integrations/models", json={"provider": "openai_compatible", "model": "stub", "base_url": model_url})
    assert r.status_code == 201, r.text


def _connect_repo(client):
    assert client.post("/api/v1/integrations/github", json={"token": "bad-token-xxxxxxxxxxxxxxxx"}).status_code == 400
    conn = client.post("/api/v1/integrations/github", json={"token": stub_github.TOKEN})
    assert conn.status_code == 201, conn.text
    cid = conn.json()["id"]
    avail = client.get(f"/api/v1/integrations/github/{cid}/available").json()
    assert avail[0]["full_name"] == "acme/shop"
    repos = client.post(f"/api/v1/integrations/github/{cid}/import", json={"full_names": ["acme/shop"]}).json()
    return repos[0]["id"]


def _analyse_plan_approve(client, pid):
    a = analyse(client, pid)
    plan = client.post(f"/api/v1/projects/{pid}/plan")
    assert plan.status_code == 200, plan.text
    ap = [x for x in client.get("/api/v1/approvals?status=pending").json() if x["project_id"] == pid and x["kind"] == "scope"][0]
    assert client.post(f"/api/v1/approvals/{ap['id']}/decide", json={"decision": "approved"}).status_code == 200
    return a


def _run_to_completion(client, pid):
    assert client.post(f"/api/v1/projects/{pid}/start").status_code == 200
    drain()
    proj = client.get(f"/api/v1/projects/{pid}").json()
    tasks = client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]
    statuses = {t["key"]: t["status"] for t in tasks}
    assert proj["status"] in ("delivered", "release_blocked"), (proj["status"], statuses)
    assert all(v == "done" for v in statuses.values()), statuses
    assert proj["progress"] == 100
    assert client.get(f"/api/v1/projects/{pid}/package").status_code == 200
    return proj, statuses


SCENARIOS = [
    pytest.param(
        "new_product",
        "Build a customer self-service web portal with a dashboard. Customers log in, view invoices and raise support tickets. "
        "Admins manage users with role based access. Store data in PostgreSQL. Pages must load in under 2 seconds. "
        "Acceptance: a customer can raise a ticket and see its status.",
        {"T-REQ", "T-ARCH", "T-UX", "T-DB", "T-API", "T-WEB", "T-REVIEW", "T-QA", "T-SEC", "T-OPS", "T-DOCS", "T-RELEASE"},
        set(), id="web-portal"),
    pytest.param(
        "new_product",
        "Build an Android and iOS mobile app in Flutter for booking salon appointments, with a REST API backend and a database. "
        "Customers pick a service, choose a time slot and pay at the salon. Staff see their daily schedule. "
        "Push reminders one hour before. Acceptance: a customer can book and cancel an appointment from the app.",
        {"T-MOB", "T-API", "T-UX"}, set(), id="android-ios-flutter"),
    pytest.param(
        "new_product",
        "Build a SaaS knowledge assistant with an AI chatbot that answers questions using an LLM over uploaded documents, "
        "Stripe subscription payments with monthly and yearly plans, and a Slack integration that posts answers to a channel. "
        "Web dashboard for admins. Acceptance: a paying subscriber can ask a question and get a cited answer.",
        {"T-AI", "T-PAY", "T-INT", "T-WEB"}, set(), id="ai-payments-integrations"),
    pytest.param(
        "new_product",
        "Build a backend REST API service with a PostgreSQL database for managing warehouse stock levels. Endpoints to "
        "create items, adjust quantities and list low-stock items. Token authentication. No user interface is needed. "
        "Acceptance: the low-stock endpoint returns items below their reorder level.",
        {"T-API", "T-DB"}, {"T-MOB", "T-PAY"}, id="api-only-service"),
]


@pytest.mark.parametrize("kind,req,must,must_not", SCENARIOS)
def test_new_product_scenarios(client, stubs, kind, req, must, must_not):
    email = f"{abs(hash(req)) % 10**8}@example.com"
    _org(client, f"Org {email}", email, stubs)
    pid = client.post("/api/v1/projects", json={"name": "Scenario", "kind": kind, "requirement": req}).json()["id"]
    analysis = _analyse_plan_approve(client, pid)
    assert analysis["completeness"]["score"] >= 50
    planned = {t["key"] for t in client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]}
    assert must <= planned, must - planned
    assert not (must_not & planned), must_not & planned
    team = client.get(f"/api/v1/projects/{pid}/team").json()
    assert team, "a team must be formed"
    _, statuses = _run_to_completion(client, pid)
    # every build task was reviewed, and the first review's findings went through the correction loop
    assert any(k.startswith("T-FIX") for k in statuses)
    files = {f["path"] for f in client.get(f"/api/v1/projects/{pid}/workspace").json()}
    assert "docs/RUNBOOK.md" in files and "README.md" in files
    with SessionLocal() as db:
        assert db.scalars(select(AgentAssignment).where(AgentAssignment.project_id == pid)).first()


def test_mobile_requirement_assigns_mobile_developer(client, stubs):
    _org(client, "Mobile Org", "mobile@example.com", stubs)
    pid = client.post("/api/v1/projects", json={"name": "App", "requirement": SCENARIOS[1].values[1]}).json()["id"]
    _analyse_plan_approve(client, pid)
    team = client.get(f"/api/v1/projects/{pid}/team").json()
    keys = {m.get("agent", {}).get("key") or m.get("key") for m in (team.get("members") if isinstance(team, dict) else team)}
    assert "mobile" in keys, keys


def test_enhancement_on_existing_repository_publishes_pull_request(client, stubs):
    _org(client, "Enh Org", "enh@example.com", stubs)
    repo_id = _connect_repo(client)
    pid = client.post("/api/v1/projects", json={
        "name": "Shop wishlist", "kind": "enhancement", "repository_id": repo_id,
        "requirement": "Add a wishlist feature to the existing Flask shop: logged-in users can save products and see their "
                       "wishlist page. Keep existing checkout behaviour unchanged. "
                       "Acceptance: a saved product appears on the wishlist."}).json()["id"]
    _analyse_plan_approve(client, pid)
    planned = {t["key"] for t in client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]}
    assert {"T-DISC", "T-IMPACT"} <= planned
    _, statuses = _run_to_completion(client, pid)
    repo = stub_github.STATE["repo"]
    # publication: a new asf/* branch and a pull request; the protected default branch is never written
    assert repo.refs["main"] == repo.base_sha
    new_branches = [b for b in repo.refs if b != "main"]
    assert new_branches and all(b.startswith("asf/") for b in new_branches)
    assert len(repo.pulls) == 1 and repo.pulls[0]["base"] == "main"
    assert "## Acceptance criteria" in repo.pulls[0]["body"] and "## Release gates" in repo.pulls[0]["body"]
    with SessionLocal() as db:
        pr = db.scalars(select(PullRequest).where(PullRequest.project_id == pid)).first()
        assert pr and pr.number == 1
    info = client.get(f"/api/v1/projects/{pid}/repository").json()
    assert info


def test_defect_fix_flow(client, stubs):
    _org(client, "Bug Org", "bug@example.com", stubs)
    repo_id = _connect_repo(client)
    pid = client.post("/api/v1/projects", json={
        "name": "Checkout crash", "kind": "defect", "repository_id": repo_id,
        "requirement": "Checkout returns HTTP 500 when the cart contains a product with no price. Expected: the product is "
                       "rejected with a clear validation message. Steps: add the product, open checkout. Acceptance: no 500 error."}).json()["id"]
    _analyse_plan_approve(client, pid)
    planned = {t["key"] for t in client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]}
    assert {"T-REPRO", "T-FIX"} <= planned and "T-WEB" not in planned and "T-UX" not in planned
    _run_to_completion(client, pid)
    assert len(stub_github.STATE["repo"].pulls) == 1


def test_enhancement_and_defect_require_a_repository(client, stubs):
    _org(client, "NoRepo Org", "norepo@example.com", stubs)
    for kind in ("enhancement", "defect"):
        pid = client.post("/api/v1/projects", json={"name": f"Change {kind}", "kind": kind,
                                                    "requirement": "Add CSV export to the reports page of our app."}).json()["id"]
        analyse(client, pid)
        r = client.post(f"/api/v1/projects/{pid}/plan")
        assert r.status_code == 409 and "repository" in r.json()["detail"]
        # selecting a repository afterwards unblocks planning
        repo_id = _connect_repo(client) if kind == "enhancement" else client.get("/api/v1/integrations/github").json()["repositories"][0]["id"]
        assert client.patch(f"/api/v1/projects/{pid}", json={"repository_id": repo_id}).status_code == 200
        assert client.post(f"/api/v1/projects/{pid}/plan").status_code == 200


def test_vague_requirement_reports_gaps(client, stubs):
    _org(client, "Vague Org", "vague@example.com", stubs)
    pid = client.post("/api/v1/projects", json={"name": "Idea", "requirement": "I want an app for my business to make more money."}).json()["id"]
    a = analyse(client, pid)
    assert a["completeness"]["score"] < 70
    assert a.get("gaps") or a.get("questions") or a["completeness"].get("missing")


def test_large_programme_requirement(client, stubs):
    _org(client, "Prog Org", "prog@example.com", stubs)
    req = ("Build an enterprise hospital management platform: patient registration, appointments, electronic health records, "
           "pharmacy inventory, laboratory orders and results, billing and insurance claims with payment gateway integration, "
           "HL7 and FHIR integration with external labs, AI triage assistant using an LLM, Android and iOS mobile apps for patients, "
           "a web portal for doctors and admins, role based access with MFA, audit logging, reporting dashboards, "
           "notifications by SMS and email, multi-branch support, data retention policies, HIPAA compliance, "
           "99.9% availability and deployment on Kubernetes in AWS. Acceptance: a patient can book, attend and pay for a visit.")
    pid = client.post("/api/v1/projects", json={"name": "HMS", "requirement": req}).json()["id"]
    a = analyse(client, pid)
    assert a["recommended_mode"] in ("programme", "agent_team")
    plan = client.post(f"/api/v1/projects/{pid}/plan").json()
    assert plan["tasks"] >= 14
    planned = {t["key"] for t in client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]}
    assert {"T-MOB", "T-AI", "T-PAY", "T-INT", "T-WEB"} <= planned


def _docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
                   f'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


@pytest.mark.parametrize("name,data", [
    ("requirements.txt", b"Build an employee leave management web app. Employees request leave, managers approve it. "
                         b"Acceptance: an approved request reduces the leave balance."),
    ("spec.md", b"# Leave app\nEmployees request leave in a web dashboard; managers approve. Store data in PostgreSQL."),
    ("brief.docx", _docx("Build an employee leave management web app with a dashboard and PostgreSQL database.")),
])
def test_requirement_from_uploaded_document(client, stubs, name, data):
    email = f"doc-{name.replace('.', '-')}@example.com"
    _org(client, f"Doc {name}", email, stubs)
    pid = client.post("/api/v1/projects", json={"name": "From document"}).json()["id"]
    r = client.post(f"/api/v1/projects/{pid}/uploads", files={"file": (name, data, "application/octet-stream")})
    assert r.status_code == 201, r.text
    a = analyse(client, pid)
    assert a["completeness"]["score"] > 0
    reqs = client.get(f"/api/v1/projects/{pid}/requirements").json()
    assert any("leave" in (x.get("content") or "").lower() for x in reqs)
    assert client.post(f"/api/v1/projects/{pid}/uploads",
                       files={"file": ("evil.exe", b"MZ", "application/octet-stream")}).status_code == 415


def test_rejected_scope_cannot_start_then_replan(client, stubs):
    _org(client, "Reject Org", "reject@example.com", stubs)
    pid = client.post("/api/v1/projects", json={"name": "Rejected scope", "requirement": SCENARIOS[0].values[1]}).json()["id"]
    analyse(client, pid)
    client.post(f"/api/v1/projects/{pid}/plan")
    ap = [x for x in client.get("/api/v1/approvals?status=pending").json() if x["project_id"] == pid][0]
    assert client.post(f"/api/v1/approvals/{ap['id']}/decide", json={"decision": "rejected", "comment": "Too big"}).status_code == 200
    assert client.post(f"/api/v1/projects/{pid}/start").status_code == 409
    assert client.post(f"/api/v1/projects/{pid}/plan").status_code == 200
    assert [x for x in client.get("/api/v1/approvals?status=pending").json() if x["project_id"] == pid]


def test_pause_resume_cancel_and_retry_after_model_added(client, stubs):
    register(client, "Ops Org", "ops@example.com")  # no model yet
    pid = client.post("/api/v1/projects", json={"name": "Ops", "requirement": SCENARIOS[0].values[1]}).json()["id"]
    _analyse_plan_approve(client, pid)
    client.post(f"/api/v1/projects/{pid}/start")
    drain(5)
    tasks = client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]
    blocked = [t for t in tasks if t["status"] == "blocked"]
    assert blocked
    # add a model, retry the blocked task, and the project carries on to the end
    client.post("/api/v1/integrations/models", json={"provider": "openai_compatible", "model": "stub", "base_url": stubs})
    assert client.post(f"/api/v1/projects/{pid}/pause").status_code == 200
    assert client.get(f"/api/v1/projects/{pid}").json()["status"] == "paused"
    assert client.post(f"/api/v1/projects/{pid}/resume").status_code == 200
    for t in blocked:
        client.post(f"/api/v1/projects/{pid}/tasks/{t['id']}/retry")
    drain()
    proj = client.get(f"/api/v1/projects/{pid}").json()
    assert proj["status"] in ("delivered", "release_blocked"), proj["status"]
    # a second project can be cancelled mid-flight
    pid2 = client.post("/api/v1/projects", json={"name": "Ops2", "requirement": SCENARIOS[0].values[1]}).json()["id"]
    _analyse_plan_approve(client, pid2)
    client.post(f"/api/v1/projects/{pid2}/start")
    run_once()
    assert client.post(f"/api/v1/projects/{pid2}/cancel").status_code == 200
    assert client.get(f"/api/v1/projects/{pid2}").json()["status"] == "cancelled"


def test_deployment_approval_and_health_verification(client, stubs):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Ok(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

    site = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    try:
        _org(client, "Deploy Org", "deploy@example.com", stubs)
        pid = client.post("/api/v1/projects", json={"name": "Deployable", "requirement": SCENARIOS[3].values[1]}).json()["id"]
        _analyse_plan_approve(client, pid)
        _run_to_completion(client, pid)
        dep = client.post(f"/api/v1/projects/{pid}/deployments", json={"environment": "staging"}).json()
        url = f"http://127.0.0.1:{site.server_address[1]}"
        assert client.post(f"/api/v1/projects/{pid}/deployments/{dep['id']}/report", json={"url": url}).status_code == 409
        ap = [x for x in client.get("/api/v1/approvals?status=pending").json() if x["project_id"] == pid and x["kind"] == "deployment"][0]
        client.post(f"/api/v1/approvals/{ap['id']}/decide", json={"decision": "approved"})
        assert client.post(f"/api/v1/projects/{pid}/deployments/{dep['id']}/report", json={"url": url}).status_code == 200
        drain(10)
        with SessionLocal() as db:
            d = db.get(Deployment, dep["id"])
            assert d.status == "live" and d.health["healthy"] is True
        assert client.post(f"/api/v1/projects/{pid}/deployments/{dep['id']}/rollback").status_code == 200
    finally:
        site.shutdown()


def test_trial_tenant_cannot_reach_internal_addresses(client, monkeypatch, stubs):
    from app.config import get_settings

    _org(client, "Ssrf Org", "ssrf@example.com", stubs)
    pid = client.post("/api/v1/projects", json={"name": "Ssrf check", "requirement": "Build a web app"}).json()["id"]
    monkeypatch.setattr(get_settings(), "allow_private_targets", False)
    for url in ("http://127.0.0.1:5432", "http://localhost/", "http://169.254.169.254/latest/meta-data", "http://10.0.0.5/",
                "http://user:pw@example.com/"):
        r = client.post(f"/api/v1/projects/{pid}/evidence/capture", json={"url": url, "phase": "current"})
        assert r.status_code == 422, (url, r.text)
    r = client.post("/api/v1/integrations/models", json={"provider": "ollama", "model": "x", "base_url": "http://127.0.0.1:11434"})
    assert r.status_code == 422
    # the model already configured on 127.0.0.1 is now refused at call time too
    from app.services.model_gateway import ModelUnavailable, resolve_provider

    with SessionLocal() as db:
        tid = db.get(Project, pid).tenant_id
        with pytest.raises(ModelUnavailable):
            resolve_provider(db, tid)


@pytest.mark.parametrize("text,present,absent", [
    ("Booking web app for a dental clinic with an Android app. Email reminders.",
     {"frontend_development", "mobile_development", "backend_development", "ui_ux_design"}, {"ai_engineering"}),
    ("Employees upload receipts to storage; managers approve them.", set(), {"ai_engineering", "frontend_development"}),
    ("Add an AI chatbot using an LLM and Stripe payments.", {"ai_engineering", "payment_integration"}, set()),
    ("Integration with Slack and a webhook for Jira.", {"third_party_integration"}, set()),
    ("Static landing page website for a bakery.", {"frontend_development"}, {"database_development"}),
])
def test_capability_detection_uses_whole_words(text, present, absent):
    from app.services.requirements import required_capabilities

    caps = set(required_capabilities(text, "new_product"))
    assert present <= caps, present - caps
    assert not (absent & caps), absent & caps


def test_archive_frees_a_trial_project_slot(client, stubs, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "trial_max_projects", 1)
    register(client, "Archive Org", "archive@example.com")
    pid = client.post("/api/v1/projects", json={"name": "First", "requirement": SCENARIOS[0].values[1]}).json()["id"]
    assert client.post("/api/v1/projects", json={"name": "Second", "requirement": "x" * 40}).status_code == 403
    assert client.post(f"/api/v1/projects/{pid}/archive").status_code == 200
    assert all(x["id"] != pid for x in client.get("/api/v1/projects").json())
    assert [x["id"] for x in client.get("/api/v1/projects?status=archived").json()] == [pid]
    assert client.post("/api/v1/projects", json={"name": "Second", "requirement": "x" * 40}).status_code == 201


def test_things_the_requirement_rules_out_are_not_planned():
    from app.services import requirements

    text = ("TaskNest: a small to-do app. People sign up with their name, email and password. There is an Android and "
            "iPhone app (Flutter) and one Node.js Express server with a PostgreSQL database. No sample data: a new user "
            "starts with an empty list. Keep it small: no admin web app, no payments, no third-party sign-in.")
    caps = requirements.required_capabilities(text, "new_product")
    assert "payment_integration" not in caps and "frontend_development" not in caps
    assert {"mobile_development", "backend_development", "database_development"} <= set(caps)
    # without the exclusions the usual admin console and payments are still planned
    caps2 = requirements.required_capabilities("A shop app for Android with Stripe payments.", "new_product")
    assert {"payment_integration", "frontend_development"} <= set(caps2)


def test_a_mobile_app_that_rules_out_a_web_app_and_payments_gets_neither_planned(client, stubs):
    _org(client, "Nest Org", "nest@example.com", stubs)
    req = ("TaskNest: a small to-do app for one person. People sign up with their name, email and password, then sign "
           "in. They add, complete and delete their own tasks. There is an Android and iPhone app (Flutter) and one "
           "Node.js Express server with a PostgreSQL database. No sample data. Keep it small: no admin web app, no "
           "payments, no third-party sign-in.")
    pid = client.post("/api/v1/projects", json={"name": "Nest", "requirement": req}).json()["id"]
    analyse(client, pid)
    client.post(f"/api/v1/projects/{pid}/plan?use_rules=true")
    planned = {t["key"] for t in client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]}
    assert {"T-MOB", "T-API"} <= planned
    assert not planned & {"T-WEB", "T-PAY", "T-INT"}
