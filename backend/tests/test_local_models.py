"""Local-first model routing: open-weight models on Ollama are tried first, per role, and agents fall back to
the organisation's own key when a local model fails or returns unusable output."""
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import AgentMessage
from tests import stub_model
from tests.test_delivery_flow import _setup_project, drain


def _local(monkeypatch, url, code="qwen3-coder:30b", review="devstral-small-2:24b", general="qwen3:14b"):
    s = get_settings()
    monkeypatch.setattr(s, "local_model_url", url)
    monkeypatch.setattr(s, "local_model_code", code)
    monkeypatch.setattr(s, "local_model_review", review)
    monkeypatch.setattr(s, "local_model_general", general)


def _tasks(client, pid):
    return {t["key"]: t for t in client.get(f"/api/v1/projects/{pid}/graph").json()["tasks"]}


def test_trial_org_delivers_on_local_models_without_a_key(client, monkeypatch):
    srv, url = stub_model.start()
    try:
        _local(monkeypatch, url.removesuffix("/v1"))
        stub_model.STATE["ollama_models"].clear()
        pid = _setup_project(client, "Local Org", "local@example.com")
        assert client.get("/api/v1/integrations/models").json()["local"]["enabled"] is True
        assert client.post(f"/api/v1/projects/{pid}/start").status_code == 200
        drain()
        proj = client.get(f"/api/v1/projects/{pid}").json()
        tasks = _tasks(client, pid)
        assert proj["status"] in ("delivered", "release_blocked"), {k: t["status"] for k, t in tasks.items()}
        assert all(t["status"] == "done" for t in tasks.values())
        used = set(stub_model.STATE["ollama_models"])
        # each role went to its own local model; review ran on a different model family from the developer
        assert {"qwen3-coder:30b", "devstral-small-2:24b", "qwen3:14b"} <= used
        assert client.get(f"/api/v1/projects/{pid}/package").status_code == 200
    finally:
        srv.shutdown()


def test_falls_back_to_org_key_when_local_output_is_unusable(client, monkeypatch):
    srv, url = stub_model.start()
    try:
        _local(monkeypatch, url.removesuffix("/v1"), code="broken-coder:1b")
        pid = _setup_project(client, "Fallback Org", "fallback@example.com")
        r = client.post("/api/v1/integrations/models", json={"provider": "openai_compatible", "model": "stub", "base_url": url})
        assert r.status_code == 201
        assert client.post(f"/api/v1/projects/{pid}/start").status_code == 200
        drain()
        tasks = _tasks(client, pid)
        assert all(t["status"] == "done" for t in tasks.values()), {k: t["status"] for k, t in tasks.items()}
        with SessionLocal() as db:
            msgs = db.scalars(select(AgentMessage.content).where(AgentMessage.project_id == pid)).all()
        assert any("Fell back from ollama/broken-coder:1b" in m for m in msgs)
        assert any("Model stub:" in m for m in msgs)  # the org's own model did the coding
    finally:
        srv.shutdown()


def test_local_server_down_and_no_key_blocks_with_clear_reason(client, monkeypatch):
    _local(monkeypatch, "http://127.0.0.1:9")  # nothing listens here
    pid = _setup_project(client, "Down Org", "down@example.com")
    assert client.post(f"/api/v1/projects/{pid}/start").status_code == 200
    drain(10)
    blocked = [t for t in _tasks(client, pid).values() if t["status"] in ("blocked", "failed")]
    assert blocked and "unreachable" in (blocked[0]["error"] or "")
    client.post(f"/api/v1/projects/{pid}/cancel")
