"""Self-service sign-up: trial organisation, email verification, abuse controls and trial caps."""
import re

from app import mailer
from app.config import get_settings
from app.routers import auth as auth_router
from tests.conftest import register

PW = "SignupPassw0rd!1"


def _body(email, org="Signup Org", **extra):
    return {"organisation": org, "name": "Sam", "email": email, "password": PW, "accept_terms": True, **extra}


def test_public_config(client):
    r = client.get("/api/v1/auth/config")
    assert r.status_code == 200
    assert r.json()["signup_enabled"] is True
    assert r.json()["trial"]["max_projects"] == get_settings().trial_max_projects


def test_signup_creates_trial_org_and_session(client):
    u = register(client, "Open Org", "open@example.com")
    assert u["role"] == "org_owner" and u["tenant"]["plan"] == "trial"
    assert client.get("/api/v1/auth/me").status_code == 200


def test_terms_required_and_honeypot(client):
    r = client.post("/api/v1/auth/register", json={**_body("noterms@example.com"), "accept_terms": False})
    assert r.status_code == 422
    r = client.post("/api/v1/auth/register", json=_body("bot@example.com", website="http://spam"))
    assert r.status_code == 201 and r.json()["verification_required"] is True
    # nothing was created: a real sign-up with that email still works
    assert client.post("/api/v1/auth/register", json=_body("bot@example.com", org="Real Org")).status_code == 201


def test_duplicate_email_rejected(client):
    register(client, "Dup Org", "dup@example.com")
    assert client.post("/api/v1/auth/register", json=_body("dup@example.com", org="Dup 2")).status_code == 409


def test_signup_disabled(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "allow_signup", False)
    assert client.post("/api/v1/auth/register", json=_body("off@example.com")).status_code == 403
    assert client.get("/api/v1/auth/config").json()["signup_enabled"] is False


def test_per_ip_daily_quota(client, monkeypatch):
    import uuid

    monkeypatch.setattr(get_settings(), "signup_per_ip_per_day", 1)
    ip = f"203.0.113.{uuid.uuid4().int % 250}-{uuid.uuid4().hex[:6]}"
    h = {"X-Real-Ip": ip}
    assert client.post("/api/v1/auth/register", json=_body("q1@example.com", org="Q1"), headers=h).status_code == 201
    r = client.post("/api/v1/auth/register", json=_body("q2@example.com", org="Q2"), headers=h)
    assert r.status_code == 429


def test_email_verification_flow(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(s, "smtp_from", "ASF <no-reply@example.com>")
    sent = []
    monkeypatch.setattr(auth_router, "send_mail_safely", lambda to, subj, text, html=None: sent.append((to, text)))
    r = client.post("/api/v1/auth/register", json=_body("verify@example.com", org="Verify Org"))
    assert r.status_code == 201 and r.json()["verification_required"] is True
    assert client.get("/api/v1/auth/me").status_code == 401  # no session before verification
    assert len(sent) == 1 and sent[0][0] == "verify@example.com"
    # cannot sign in until verified
    r = client.post("/api/v1/auth/login", json={"email": "verify@example.com", "password": PW})
    assert r.status_code == 403 and r.json()["detail"] == "email_not_verified"
    # resend answers the same for unknown emails
    assert client.post("/api/v1/auth/resend-verification", json={"email": "nobody@example.com"}).json() == {"ok": True}
    assert client.post("/api/v1/auth/resend-verification", json={"email": "verify@example.com"}).status_code == 200
    assert len(sent) == 2
    token = re.search(r"token=([\w\-\.]+)", sent[0][1]).group(1)
    assert client.post("/api/v1/auth/verify-email", json={"token": "garbage-token-value"}).status_code == 400
    r = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert r.status_code == 200 and r.json()["user"]["email_verified"] is True
    assert client.get("/api/v1/auth/me").status_code == 200
    assert client.post("/api/v1/auth/login", json={"email": "verify@example.com", "password": PW}).status_code == 200


def test_verification_token_is_not_a_session(client, monkeypatch):
    from app.security import create_purpose_token

    u = register(client, "Token Org", "token@example.com")
    client.cookies.clear()
    client.cookies.set("asf_session", create_purpose_token(u["id"], "verify", 0))
    assert client.get("/api/v1/auth/me").status_code == 401


def test_trial_project_and_user_caps(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_max_projects", 2)
    monkeypatch.setattr(get_settings(), "trial_max_users", 2)
    register(client, "Cap Org", "cap@example.com")
    for i in range(2):
        assert client.post("/api/v1/projects", json={"name": f"P{i}", "requirement": "Build a thing"}).status_code == 201
    r = client.post("/api/v1/projects", json={"name": "P3", "requirement": "Build a thing"})
    assert r.status_code == 403 and "Trial" in r.json()["detail"]
    assert client.post("/api/v1/admin/users", json={"email": "cap2@example.com", "name": "B", "role": "developer"}).status_code == 201
    r = client.post("/api/v1/admin/users", json={"email": "cap3@example.com", "name": "C", "role": "developer"})
    assert r.status_code == 403


def test_trial_cannot_use_platform_model(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import Tenant
    from app.services.model_gateway import ModelUnavailable, resolve_provider

    s = get_settings()
    monkeypatch.setattr(s, "model_provider", "anthropic")
    monkeypatch.setattr(s, "model_api_key", "sk-platform")
    u = register(client, "Model Org", "model@example.com")
    with SessionLocal() as db:
        try:
            resolve_provider(db, u["tenant_id"])
            raise AssertionError("trial tenant must not use the platform key")
        except ModelUnavailable as e:
            assert "own model key" in str(e)
        ent = db.query(Tenant).filter(Tenant.plan != "trial").first()
        assert resolve_provider(db, ent.id).source == "platform"


def test_mailer_refuses_without_smtp():
    try:
        mailer.send_mail("a@example.com", "s", "t")
        raise AssertionError("expected MailNotConfigured")
    except mailer.MailNotConfigured:
        pass
