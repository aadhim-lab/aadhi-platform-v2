"""On local models a build step plans its files and writes them a few at a time, resuming after a failure."""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import Project, Task
from app.services import runtime, storage
from tests.conftest import register

PLAN = [{"path": f"mobile/lib/f{i}.dart", "purpose": f"part {i}"} for i in range(5)]


def _setup(client, monkeypatch, email):
    s = get_settings()
    monkeypatch.setattr(s, "local_model_url", "http://ollama.test:11434")
    monkeypatch.setattr(s, "local_staged_files_per_call", 2)
    register(client, "Staged Org " + email, email)
    pid = client.post("/api/v1/projects", json={"name": "Staged", "requirement": "Build an Android app"}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        t = Task(tenant_id=p.tenant_id, project_id=pid, key="T-MOB", title="Mobile application", kind="develop",
                 capability="mobile_development", objective="Implement the app", expected_output="Flutter app",
                 input_context={})
        db.add(t)
        db.commit()
        return pid, t.id


def test_staged_develop_writes_in_batches_and_resumes_after_a_failure(client, monkeypatch):
    pid, tid = _setup(client, monkeypatch, "staged@example.com")
    calls: list[str] = []
    fail_once = {"left": 1}

    def fake_agent(db, project, task, prompt, max_tokens=32000):
        calls.append(prompt)
        if "Do not write any file contents yet" in prompt:
            return {"summary": "Kalandurai mobile app", "files": PLAN + [{"path": "../escape.txt", "purpose": "x"}],
                    "assumptions": ["LiveKit"]}
        asked = prompt.split("Write now only these files, complete and production-ready, consistent with the plan "
                             "and the files above: ")[1].split(". Other files")[0].split(", ")
        if len(calls) == 3 and fail_once["left"]:
            fail_once["left"] = 0
            raise RuntimeError("Local model error 500")
        return {"summary": "", "files": [{"path": p, "content": f"// {p}\n"} for p in asked]}

    monkeypatch.setattr(runtime, "call_agent", fake_agent)
    with SessionLocal() as db:
        project, task = db.get(Project, pid), db.get(Task, tid)
        with pytest.raises(RuntimeError, match="500"):
            runtime.h_develop(db, project, task)
        state = db.get(Task, tid).input_context["staged"]
        assert [p["path"] for p in state["plan"]] == [p["path"] for p in PLAN]  # unsafe path dropped
        assert state["done"] == ["mobile/lib/f0.dart", "mobile/lib/f1.dart"]

        n_before = len(calls)
        out = runtime.h_develop(db, db.get(Project, pid), db.get(Task, tid))  # the retry resumes
    resumed = calls[n_before:]
    assert not any("Do not write any file contents yet" in c for c in resumed)  # no new plan
    assert "f2.dart, mobile/lib/f3.dart" in resumed[0] and "Already written by this task: mobile/lib/f1.dart" in resumed[0]
    assert "f4.dart" in resumed[-1] and len(resumed) == 2
    assert out["files"] == [p["path"] for p in PLAN] and out["summary"] == "Kalandurai mobile app"
    with SessionLocal() as db:
        p = db.get(Project, pid)
        assert set(storage.read_workspace(p.tenant_id, p.id)) >= {x["path"] for x in PLAN}


def test_corrections_and_cloud_only_setups_stay_single_shot(client, monkeypatch):
    pid, tid = _setup(client, monkeypatch, "single@example.com")
    prompts = []

    def fake_agent(db, project, task, prompt, max_tokens=32000):
        prompts.append(prompt)
        return {"summary": "ok", "files": [{"path": "mobile/lib/main.dart", "content": "void main() {}\n"}]}

    monkeypatch.setattr(runtime, "call_agent", fake_agent)
    monkeypatch.setattr(get_settings(), "local_staged_develop", False)
    with SessionLocal() as db:
        out = runtime.h_develop(db, db.get(Project, pid), db.get(Task, tid))
    assert out["files"] == ["mobile/lib/main.dart"] and len(prompts) == 1
    assert "Do not write any file contents yet" not in prompts[0]


def test_staged_step_sees_existing_files_it_plans_to_change(client, monkeypatch):
    pid, tid = _setup(client, monkeypatch, "existing@example.com")
    with SessionLocal() as db:
        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "src/server.js", "app.get('/api/meetings', listMeetings)\n")
    prompts = []

    def fake_agent(db, project, task, prompt, max_tokens=32000):
        prompts.append(prompt)
        if "Do not write any file contents yet" in prompt:
            return {"summary": "ops", "files": [{"path": "src/server.js", "purpose": "add /health"},
                                                {"path": "Dockerfile", "purpose": "image"}]}
        return {"files": [{"path": "src/server.js", "content": "x"}, {"path": "Dockerfile", "content": "FROM node"}]}

    monkeypatch.setattr(runtime, "call_agent", fake_agent)
    with SessionLocal() as db:
        runtime.h_develop(db, db.get(Project, pid), db.get(Task, tid))
    assert "Current content of src/server.js" in prompts[1] and "listMeetings" in prompts[1]
    assert "only if your part must change it" in prompts[0]


def test_a_batch_too_long_for_the_model_is_written_one_file_at_a_time(client, monkeypatch):
    pid, tid = _setup(client, monkeypatch, "overflow@example.com")
    asked_log = []

    def fake_agent(db, project, task, prompt, max_tokens=32000):
        if "Do not write any file contents yet" in prompt:
            return {"summary": "s", "files": PLAN[:3]}
        asked = prompt.split("consistent with the plan and the files above: ")[1].split(". Other files")[0].split(", ")
        asked_log.append(asked)
        if len(asked) > 1:
            raise RuntimeError("ollama/qwen3-coder:30b (try 1): Local model qwen3-coder:30b ran out of output tokens")
        return {"files": [{"path": asked[0], "content": "x" * 5000}]}

    monkeypatch.setattr(runtime, "call_agent", fake_agent)
    with SessionLocal() as db:
        out = runtime.h_develop(db, db.get(Project, pid), db.get(Task, tid))
    assert out["files"] == [p["path"] for p in PLAN[:3]]
    assert [len(a) for a in asked_log] == [2, 1, 1, 1]  # f0+f1 too long, then one file per call for the rest


def test_oversized_rewrites_and_overflowing_files_are_skipped_not_blocking(client, monkeypatch):
    pid, tid = _setup(client, monkeypatch, "skip@example.com")
    with SessionLocal() as db:
        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "openapi.yaml", "paths:\n" + "  /x: {}\n" * 3000)
    asked_log = []

    def fake_agent(db, project, task, prompt, max_tokens=32000):
        if "Do not write any file contents yet" in prompt:
            return {"summary": "s", "files": [{"path": "src/a.js", "purpose": "a"}, {"path": "openapi.yaml", "purpose": "spec"},
                                              {"path": "src/huge.js", "purpose": "huge"}]}
        asked = prompt.split("consistent with the plan and the files above: ")[1].split(". Other files")[0].split(", ")
        asked_log.append(asked)
        if "src/huge.js" in asked:
            raise RuntimeError("Local model qwen3-coder:30b ran out of output tokens")
        return {"files": [{"path": x, "content": "ok"} for x in asked]}

    monkeypatch.setattr(runtime, "call_agent", fake_agent)
    monkeypatch.setattr(get_settings(), "local_staged_files_per_call", 1)
    with SessionLocal() as db:
        out = runtime.h_develop(db, db.get(Project, pid), db.get(Task, tid))
        state = db.get(Task, tid).input_context["staged"]
    assert out["files"] == ["src/a.js"]
    assert state["skipped"] == ["openapi.yaml", "src/huge.js"]
    assert ["openapi.yaml"] not in asked_log  # never asked to rewrite the large file
    assert asked_log.count(["src/huge.js"]) == 2  # normal try, then a smaller-context try, then skipped
    assert any("too large" in n for n in out["notes"])
