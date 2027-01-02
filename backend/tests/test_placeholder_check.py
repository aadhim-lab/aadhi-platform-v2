"""The review step flags shipped code that simulates what the requirement asks for (never mock data as real)."""
from __future__ import annotations

from app.db import SessionLocal
from app.models import Project, Task
from app.services import runtime, scanners, storage
from tests.conftest import register

ROOM = """class _MeetingRoomScreenState {
  Future<void> _initializeRoom() async {
      // In a real implementation, this would connect to LiveKit using tokens
      // For now, we'll simulate the connection
      _participants = [RemoteParticipant('participant1', 'John Doe')];
  }
}
"""


def test_placeholder_scan_flags_simulation_in_source_not_in_tests_or_docs():
    files = {"mobile/lib/screens/meeting_room_screen.dart": ROOM,
             "mobile/test/room_test.dart": "// mock data for the test\n",
             "docs/notes.md": "In a real implementation we would ...",
             "src/routes/meetings.js": "router.get('/', list) // real handler\n",
             "src/pay.py": "def pay():\n    raise NotImplementedError  # TODO: implement Stripe\n"}
    found = scanners.placeholder_scan(files)
    assert {f["file"] for f in found} == {"mobile/lib/screens/meeting_room_screen.dart", "src/pay.py"}
    room = next(f for f in found if f["file"].endswith(".dart"))
    assert room["severity"] == "high" and room["line"] == 3


def test_review_sends_simulated_code_back_even_when_the_model_approves(client, monkeypatch):
    register(client, "Stub Org", "stub@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Stub", "requirement": "Video meeting app"}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        storage.write_workspace_file(p.tenant_id, p.id, "mobile/lib/screens/meeting_room_screen.dart", ROOM)
        t = Task(tenant_id=p.tenant_id, project_id=pid, key="T-REVIEW", title="Independent code review", kind="review",
                 capability="code_review", objective="Review", expected_output="Verdict", input_context={})
        db.add(t)
        db.commit()
        tid = t.id
    monkeypatch.setattr(runtime, "call_agent", lambda *a, **k: {"verdict": "approve", "summary": "ok", "findings": []})
    monkeypatch.setattr(runtime, "_correction", lambda db, project, gate, defects, source: False)
    with SessionLocal() as db:
        out = runtime.h_review(db, db.get(Project, pid), db.get(Task, tid))
    assert out["verdict"] == "changes_requested"
    assert [f["file"] for f in out["findings"]] == ["mobile/lib/screens/meeting_room_screen.dart"]


def test_findings_go_to_the_specialist_who_wrote_the_file(client):
    from sqlalchemy import select

    register(client, "Owner Org", "fix-owner@example.com")
    pid = client.post("/api/v1/projects", json={"name": "Owner", "requirement": "Video meeting app"}).json()["id"]
    with SessionLocal() as db:
        p = db.get(Project, pid)
        mk = lambda key, cap, files: Task(tenant_id=p.tenant_id, project_id=pid, key=key, title=key, kind="develop",  # noqa: E731
                                          capability=cap, objective="x", expected_output="x", input_context={},
                                          status="done", output={"files": files})
        db.add_all([mk("T-API", "backend_development", ["src/app.js"]),
                    mk("T-MOB", "mobile_development", ["mobile/lib/screens/meeting_room_screen.dart"]),
                    mk("T-WEB", "frontend_development", ["web/admin/src/App.js"])])
        gate = Task(tenant_id=p.tenant_id, project_id=pid, key="T-REVIEW", title="Review", kind="review",
                    capability="code_review", objective="x", expected_output="x", input_context={}, status="running")
        db.add(gate)
        db.commit()
        defects = [{"severity": "high", "file": "mobile/lib/screens/meeting_room_screen.dart", "message": "simulated"},
                   {"severity": "high", "file": "web/admin/src/Other.js", "message": "x"},
                   {"severity": "high", "file": "src/app.js", "message": "y"}]
        assert runtime._correction(db, db.get(Project, pid), gate, defects, "review")
        db.commit()
        fixes = db.scalars(select(Task).where(Task.correction_of == gate.id)).all()
    caps = {f.input_context["defects"][0]["file"]: f.capability for f in fixes}
    assert caps == {"mobile/lib/screens/meeting_room_screen.dart": "mobile_development",
                    "web/admin/src/Other.js": "frontend_development", "src/app.js": "backend_development"}
