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
        assert any("Model attempt failed, trying next: ollama/broken-coder:1b" in m for m in msgs)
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


def test_chain_order_local_first_then_keys_and_trials_skip_paid_fallbacks(client, monkeypatch):
    from app.models import Tenant
    from app.services import model_gateway as mg

    s = get_settings()
    _local(monkeypatch, "http://ollama:11434")
    monkeypatch.setattr(s, "model_provider", "anthropic")
    monkeypatch.setattr(s, "model_api_key", "k1")
    monkeypatch.setattr(s, "openai_api_key", "k2")
    monkeypatch.setattr(s, "deepseek_api_key", "k3")
    with SessionLocal() as db:
        paid = Tenant(name="Paid Co", slug="paid-co-chain", plan="enterprise")
        trial = Tenant(name="Trial Co", slug="trial-co-chain", plan="trial")
        db.add_all([paid, trial])
        db.commit()
        chain = mg.resolve_chain(db, paid.id, "code")
        assert [(c.source, c.provider, c.model) for c in chain] == [
            ("local", "ollama", "qwen3-coder:30b"), ("platform", "anthropic", "claude-opus-5-5"),
            ("platform", "openai", "gpt-4.1"), ("platform", "openai_compatible", "deepseek-chat")]
        assert [c.source for c in mg.resolve_chain(db, trial.id, "review")] == ["local"]
        # Roles not listed as local-first go to the cloud chain first and keep the local model as a fallback;
        # trial orgs still run on the local model.
        monkeypatch.setattr(s, "local_model_roles", "review,general")
        assert [c.provider for c in mg.resolve_chain(db, paid.id, "code")] == [
            "anthropic", "openai", "openai_compatible", "ollama"]
        assert [c.source for c in mg.resolve_chain(db, trial.id, "code")] == ["local"]
        assert mg.resolve_chain(db, paid.id, "review")[0].provider == "ollama"


def test_local_model_gets_a_repair_retry_before_falling_back(monkeypatch):
    from app.services import model_gateway as mg

    calls = []

    def fake_call(cfg, system, prompt, max_tokens, effort, json_mode=False):
        calls.append((cfg.source, "previous answer could not be used" in prompt))
        text = "oops" if len(calls) == 1 else '{"ok": true}'
        return mg.Completion(text, cfg.model, cfg.provider, 1, 1, 0.0, 1)

    monkeypatch.setattr(mg, "_call", fake_call)
    monkeypatch.setattr(mg, "resolve_chain", lambda db, t, role="general": [mg.ProviderConfig("ollama", "m", "", "u", "local")])
    res = mg.complete_json(None, None, "sys", "prompt", role="code")
    assert res.data == {"ok": True} and calls == [("local", False), ("local", True)]


def test_analysis_is_instant_and_refined_in_background(client, monkeypatch):
    from tests.conftest import register

    srv, url = stub_model.start()
    try:
        _local(monkeypatch, url.removesuffix("/v1"))
        register(client, "Async Org", "async@example.com")
        req = "Build a CRM for a sales team to track leads and deals. Login with roles. Acceptance: pipeline value per stage."
        pid = client.post("/api/v1/projects", json={"name": "Async CRM", "requirement": req}).json()["id"]
        a = client.post(f"/api/v1/projects/{pid}/analyse").json()["analysis"]
        assert a["engine"] == "rules" and a["refining"] is True
        r = client.post(f"/api/v1/projects/{pid}/plan")
        assert r.status_code == 409 and "refining" in r.json()["detail"]
        drain(5)
        a = client.get(f"/api/v1/projects/{pid}").json()["analysis"]
        assert a["engine"] == "model:qwen3:14b" and not a["refining"]
        assert any("Analysis ready" in n["title"] for n in client.get("/api/v1/notifications").json()["items"])
        # re-analyse, then plan straight away with the rule-based analysis
        client.post(f"/api/v1/projects/{pid}/analyse")
        assert client.post(f"/api/v1/projects/{pid}/plan?use_rules=true").status_code == 200
        drain(5)  # the late refinement must not overwrite the analysis the plan was built from
        a = client.get(f"/api/v1/projects/{pid}").json()["analysis"]
        assert a["engine"] == "rules" and a.get("refine_skipped")
    finally:
        srv.shutdown()


def test_oversized_prompt_skips_local_when_a_fallback_exists(monkeypatch):
    from app.services import model_gateway as mg

    used = []

    def fake_call(cfg, system, prompt, max_tokens, effort, json_mode=False):
        used.append(cfg.source)
        return mg.Completion('{"ok": 1}', cfg.model, cfg.provider, 1, 1, 0.0, 1)

    monkeypatch.setattr(mg, "_call", fake_call)
    chain = [mg.ProviderConfig("ollama", "m", "", "u", "local"), mg.ProviderConfig("anthropic", "c", "k", "", "platform")]
    monkeypatch.setattr(mg, "resolve_chain", lambda db, t, role="general": chain)
    res = mg.complete_json(None, None, "sys", "x" * 200_000, role="code")
    assert used == ["platform"] and "too large" in res.attempts[0]
    # with no other provider the local model still gets the job, with an output budget that fits its window
    monkeypatch.setattr(mg, "resolve_chain", lambda db, t, role="general": chain[:1])
    used.clear()
    mg.complete_json(None, None, "sys", "x" * 200_000, role="code")
    assert used == ["local"]
    assert mg._output_budget("x" * 30_000, 32000) == get_settings().local_model_context - 10_001 - 256


def test_local_models_split_findings_into_small_corrective_tasks(client, monkeypatch):
    from app.models import Project, Task
    from app.services import runtime

    _local(monkeypatch, "http://ollama:11434")
    pid = _setup_project(client, "Split Org", "split@example.com")
    with SessionLocal() as db:
        project = db.get(Project, pid)
        review = db.scalars(select(Task).where(Task.project_id == pid, Task.kind == "review")).first()
        defects = [{"severity": "high", "file": f"app/f{i}.py", "message": f"Fix {i}"} for i in range(5)]
        assert runtime._correction(db, project, review, defects, "review")
        db.commit()
        fixes = db.scalars(select(Task).where(Task.project_id == pid, Task.correction_of == review.id)).all()
        assert sorted(len(f.input_context["defects"]) for f in fixes) == [1, 2, 2]


def test_existing_large_correction_is_split_when_it_runs_on_local_models(client, monkeypatch):
    from app.models import Project, Task, TaskDependency
    from app.services import runtime

    pid = _setup_project(client, "Split Later Org", "split-later@example.com")
    with SessionLocal() as db:
        project = db.get(Project, pid)
        review = db.scalars(select(Task).where(Task.project_id == pid, Task.kind == "review")).first()
        defects = [{"severity": "high", "file": f"app/f{i}.py", "message": f"Fix {i}"} for i in range(6)]
        assert runtime._correction(db, project, review, defects, "review")  # local models off: one task
        db.commit()
        big = db.scalars(select(Task).where(Task.project_id == pid, Task.correction_of == review.id)).one()
        _local(monkeypatch, "http://ollama:11434")
        runtime._split_large_correction(db, project, big)
        fixes = db.scalars(select(Task).where(Task.project_id == pid, Task.correction_of == review.id)).all()
        assert sorted(len(f.input_context["defects"]) for f in fixes) == [2, 2, 2]
        waits_on = set(db.scalars(select(TaskDependency.depends_on_id).where(TaskDependency.task_id == review.id)))
        assert {f.id for f in fixes} <= waits_on


def test_security_review_risks_become_findings_and_vague_alarms_fail_the_gate():
    from app.services.runtime import review_findings

    listed = review_findings({"summary": "Two issues.", "risks": [
        {"severity": "high", "file": "app/auth.py", "message": "JWT secret is hardcoded"},
        {"severity": "low", "file": "", "message": "Add rate limiting"}]})
    assert [f["severity"] for f in listed] == ["high", "low"]
    vague = review_findings({"summary": "The review identifies critical issues in authentication and hardcoded secrets.",
                             "risks": []})
    assert [(f["rule"], f["severity"]) for f in vague] == [("review-reported-unlisted-risks", "high")]
    assert review_findings({"summary": "No critical or high-severity issues were found.", "risks": []}) == []
