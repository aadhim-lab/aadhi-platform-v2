# ruff: noqa: E501
"""After the release gates block a delivery, a person can start another fix-and-re-check round, and the offline checks
no longer report valid modern JavaScript as broken."""
from __future__ import annotations

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Defect, Project, Task
from app.services import scanners
from tests.conftest import register


def _blocked_project(client, email: str) -> str:
    register(client, "Improve Org", email)
    pid = client.post("/api/v1/projects", json={"name": "Blocked", "requirement": "Video meeting app"}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        mk = lambda key, kind, cap, **kw: Task(tenant_id=p.tenant_id, project_id=pid, key=key, title=key, kind=kind,  # noqa: E731
                                               capability=cap, objective="x", expected_output="x", status="done", **kw)
        db.add(mk("T-API", "develop", "backend_development", input_context={}, output={"files": ["src/app.js"]}))
        qa = mk("T-QA", "qa", "qa_engineering", input_context={"cycles": 2, "tests_written": True})
        db.add_all([qa, mk("T-REVIEW", "review", "code_review", input_context={"cycles": 2}),
                    mk("T-SEC", "security", "security_review", input_context={"cycles": 2}),
                    mk("T-DOCS", "docs", "technical_writing", input_context={}),
                    mk("T-RELEASE", "release", "release_validation", input_context={})])
        db.flush()
        db.add(Defect(tenant_id=p.tenant_id, project_id=pid, title="Check failed: src/app.js", severity="high",
                      release_blocking=True, source_task_id=qa.id))
        p.status = "release_blocked"
        db.commit()
    return pid


def test_fix_and_recheck_reopens_the_gates_with_a_fresh_budget(client):
    pid = _blocked_project(client, "improve-one@example.com")
    r = client.post(f"/api/v1/projects/{pid}/improve")
    assert r.status_code == 200, r.text
    assert r.json()["round"] == 1 and r.json()["rechecked_findings"] == 1
    with SessionLocal() as db:
        tasks = {t.key: t for t in db.scalars(select(Task).where(Task.project_id == pid))}
        assert db.get(Project, pid).status == "running"
        for k in ("T-QA", "T-REVIEW", "T-SEC", "T-DOCS", "T-RELEASE"):
            assert tasks[k].status in ("pending", "ready"), k
        assert tasks["T-QA"].input_context["cycles"] == 0 and tasks["T-QA"].input_context["tests_written"]
        assert tasks["T-API"].status == "done"
        assert tasks["T-RELEASE"].input_context["improve_rounds"] == 1
        assert {d.status for d in db.scalars(select(Defect).where(Defect.project_id == pid))} == {"superseded"}


def test_fix_and_recheck_only_when_blocked_and_is_limited(client):
    pid = _blocked_project(client, "improve-two@example.com")
    with SessionLocal() as db:
        db.get(Project, pid).status = "delivered"
        db.commit()
    assert client.post(f"/api/v1/projects/{pid}/improve").status_code == 409
    with SessionLocal() as db:
        p = db.get(Project, pid)
        p.status = "release_blocked"
        rel = db.scalars(select(Task).where(Task.project_id == pid, Task.key == "T-RELEASE")).one()
        rel.input_context = {"improve_rounds": 3}
        db.commit()
    r = client.post(f"/api/v1/projects/{pid}/improve")
    assert r.status_code == 409 and "limit" in r.json()["detail"]


def test_modern_javascript_is_not_reported_as_broken():
    files = {
        "web/src/App.js": "import React from 'react';\nexport default function App() {\n  return (<div><Nav /></div>);\n}\n",
        "web/src/api.js": "import axios from 'axios';\nexport const get = (u) => axios.get(u);\n",
        "src/dup.js": "function a() {}\nconst a = 1;\nmodule.exports = { a };\n",
    }
    res = {r["file"]: r for r in scanners.static_checks(files)["results"]}
    if res["web/src/api.js"]["status"] == "skipped":  # no node on this machine
        return
    assert res["web/src/App.js"]["status"] == "skipped"
    assert res["web/src/api.js"]["status"] == "passed"
    assert res["src/dup.js"]["status"] == "failed"
    assert res["src/dup.js"]["detail"].startswith("line 2: SyntaxError")


def test_sql_rule_needs_interpolation_inside_the_query_string():
    def hits(code):
        return [f for f in scanners.sast_scan({"src/db.js": code}) if f["rule"] == "sql-concat"]
    assert not hits("pool.query('SELECT NOW()', (err, res) => { done(); });")
    assert not hits("db.query('SELECT * FROM users WHERE id = $1', [id]);")
    assert hits("db.query('SELECT * FROM users WHERE id = ' + id);")
    assert hits("db.query(`SELECT * FROM users WHERE id = ${id}`);")


def test_server_secret_in_mobile_app_is_a_high_finding():
    code = "final s = String.fromEnvironment('LIVEKIT_API_SECRET', defaultValue: '');\n"
    hits = [f for f in scanners.sast_scan({"mobile/lib/screens/room.dart": code}) if f["rule"] == "client-side-secret"]
    assert hits and hits[0]["severity"] == "high"
    assert not [f for f in scanners.sast_scan({"src/livekit.js": "const s = process.env.LIVEKIT_API_SECRET;"})
                if f["rule"] == "client-side-secret"]


LOG = """2026-12-26T12:15:10.1Z   error \u2022 The setter 'onParticipantConnected' isn't defined for the type 'Room'. Try importing \u2022 lib/screens/meeting_room_screen.dart:67:13 \u2022 undefined_setter
2026-12-26T12:15:10.2Z   error \u2022 The setter 'onParticipantConnected' isn't defined for the type 'Room'. Try importing \u2022 lib/screens/meeting_room_screen.dart:67:13 \u2022 undefined_setter
2026-12-26T12:15:10.3Z warning \u2022 Unused import \u2022 lib/utils/validators.dart:1:8 \u2022 unused_import
2026-12-26T12:15:10.4Z    info \u2022 'withOpacity' is deprecated \u2022 lib/widgets/m.dart:3:1 \u2022 deprecated_member_use
"""


def test_real_build_compile_errors_become_fixes_for_the_mobile_developer(client):
    from app.services import mobile, runtime

    errs = mobile.analyzer_errors(LOG, "mobile")
    assert errs == [{"file": "mobile/lib/screens/meeting_room_screen.dart", "line": 67, "code": "undefined_setter",
                     "message": "The setter 'onParticipantConnected' isn't defined for the type 'Room'. Try importing"}]
    pid = _blocked_project(client, "improve-build@example.com")
    with SessionLocal() as db:
        p = db.get(Project, pid)
        db.add(Task(tenant_id=p.tenant_id, project_id=pid, key="T-MOB", title="m", kind="develop",
                    capability="mobile_development", objective="x", expected_output="x", status="done", input_context={},
                    output={"files": ["mobile/lib/screens/meeting_room_screen.dart"]}))
        db.commit()
        assert runtime.add_build_defects(db, p, errs) is False  # blocked project: waits for Fix and re-check
        db.commit()
    r = client.post(f"/api/v1/projects/{pid}/improve").json()
    assert r["build_errors"] == 1
    with SessionLocal() as db:
        fixes = db.scalars(select(Task).where(Task.project_id == pid, Task.key.like("T-FIX%"))).all()
        assert [(f.capability, f.input_context["defects"][0]["file"]) for f in fixes] == [
            ("mobile_development", "mobile/lib/screens/meeting_room_screen.dart")]
        qa = db.scalars(select(Task).where(Task.project_id == pid, Task.key == "T-QA")).one()
        assert qa.status == "pending"


def test_fix_steps_see_the_files_that_the_flagged_file_imports():
    from app.services.runtime import imported_files

    files = {"mobile/pubspec.yaml": "name: kalandurai\n",
             "mobile/lib/screens/create.dart": "import 'package:kalandurai/services/meeting_service.dart';\n"
                                               "import '../utils/validators.dart';\nimport 'package:flutter/material.dart';\n",
             "mobile/lib/services/meeting_service.dart": "class MeetingService {}\n",
             "mobile/lib/utils/validators.dart": "class Validators {}\n",
             "src/a.js": "const b = require('./b');\nimport c from '../lib/c';\n", "src/b.js": "", "lib/c.js": ""}
    assert imported_files(files, {"mobile/lib/screens/create.dart"}) == {
        "mobile/lib/services/meeting_service.dart", "mobile/lib/utils/validators.dart"}
    assert imported_files(files, {"src/a.js"}) == {"src/b.js", "lib/c.js"}
