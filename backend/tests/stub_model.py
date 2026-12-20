"""Deterministic model stub (OpenAI-compatible and Ollama native chat) used only by the test-suite."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE: dict = {"reviews": 0, "calls": 0, "ollama_models": []}


def _answer(system: str, prompt: str) -> dict:
    p = prompt
    if '"verdict"' in p:
        STATE["reviews"] += 1
        if STATE["reviews"] == 1:
            return {"verdict": "changes_requested", "summary": "Missing input validation",
                    "findings": [{"severity": "high", "file": "app/main.py", "message": "Validate lead email",
                                  "capability": "backend_development"}]}
        return {"verdict": "approve", "summary": "Looks good", "findings": [{"severity": "low", "file": "", "message": "Nit"}]}
    if '"criteria_map"' in p:
        return {"summary": "Tests", "test_plan": "Unit tests per criterion",
                "files": [{"path": "tests/test_leads.py", "content": "def test_lead():\n    assert True\n"}],
                "criteria_map": [{"code": "AC-01", "test": "tests/test_leads.py::test_lead", "method": "automated"}]}
    if '"paths"' in p and "Select up to 30" in p:
        return {"paths": ["README.md"]}
    if '"documents"' in p:
        docs = [{"path": "docs/NOTES.md", "content": "# Notes\n"}]
        if "wireframes" in p:
            docs.append({"path": "docs/wireframes/home.html", "content": "<html><body><h1>Home</h1></body></html>"})
        if "RUNBOOK" in p:
            docs += [{"path": "README.md", "content": "# CRM\n"},
                     {"path": "docs/RUNBOOK.md", "content": "# Runbook\n## Backup\npg_dump nightly\n## Rollback\nRedeploy previous image\n"}]
        return {"summary": "Documents written", "documents": docs,
                "decisions": [{"title": "Use PostgreSQL", "decision": "PostgreSQL 16", "consequences": "Managed backups"}]}
    if '"files"' in p:
        if "T-OPS" in p:
            files = [{"path": "docker-compose.yml", "content": "services: {}\n"}, {"path": ".env.example", "content": "DATABASE_URL=\n"}]
        elif "T-WEB" in p:
            files = [{"path": "web/app.js", "content": "export const x = 1;\n"}]
        elif "T-DB" in p:
            files = [{"path": "migrations/0001_init.sql", "content": "create table leads(id serial primary key);\n"}]
        else:
            files = [{"path": "app/main.py", "content": "def create_lead(email: str) -> dict:\n    return {'email': email}\n"}]
        return {"summary": "Implemented", "files": files, "assumptions": [], "notes": []}
    return {"summary": "ok", "objective": "Build a CRM", "functional": ["Track leads", "Track deals"]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence
        pass

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["calls"] += 1
        msgs = body["messages"]
        if self.path.endswith("/api/chat"):  # Ollama native
            STATE["ollama_models"].append(body["model"])
            if body["model"].startswith("broken"):
                content = "Sure! Here is the code you asked for."  # not JSON: the gateway must fall back
            else:
                content = json.dumps(_answer(msgs[0]["content"], msgs[-1]["content"]))
            out = {"message": {"role": "assistant", "content": content}, "done": True, "done_reason": "stop",
                   "prompt_eval_count": 900, "eval_count": 150}
        else:
            content = json.dumps(_answer(msgs[0]["content"], msgs[-1]["content"]))
            out = {"choices": [{"message": {"role": "assistant", "content": content}}],
                   "usage": {"prompt_tokens": 1000, "completion_tokens": 200}}
        self._send(out)

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/api/tags"):
            self._send({"models": [{"name": m} for m in ("qwen3-coder:30b", "devstral-small-2:24b", "qwen3:14b")]})
        else:
            self._send({}, 404)

    def _send(self, out: dict, code: int = 200) -> None:
        data = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start() -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"
