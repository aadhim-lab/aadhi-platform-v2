"""In-memory fake of the GitHub REST v3 endpoints ASF uses. Test-suite only.

It keeps one repository with a protected default branch and records every branch and pull request that
ASF creates, so tests can assert that publication only ever goes to asf/* branches.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TOKEN = "github_pat_test_token_0123456789"
FILES = {
    "README.md": "# Shop\nA small Flask shop.\n",
    "requirements.txt": "flask==3.0.0\n",
    "app/main.py": "from flask import Flask\napp = Flask(__name__)\n",
    "tests/test_main.py": "def test_ok():\n    assert True\n",
    ".github/workflows/ci.yml": "name: CI\n",
}


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()


class Repo:
    def __init__(self):
        self.base_sha = _sha("base")
        self.refs = {"main": self.base_sha}
        self.blobs, self.trees, self.commits, self.pulls, self.writes = {}, {}, {}, [], []


STATE = {"repo": Repo()}


def reset():
    STATE["repo"] = Repo()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _auth(self):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send(401, {"message": "Bad credentials"})
            return False
        return True

    def do_GET(self):  # noqa: N802
        if not self._auth():
            return
        r, path = STATE["repo"], urlsplit(self.path).path
        full = "acme/shop"
        if path == "/user":
            return self._send(200, {"login": "acme-bot"})
        if path == "/user/repos":
            return self._send(200, [{"full_name": full, "private": True, "default_branch": "main",
                                     "permissions": {"push": True}, "pushed_at": "2026-12-01T00:00:00Z"}])
        if path == f"/repos/{full}":
            return self._send(200, {"full_name": full, "default_branch": "main", "private": True,
                                    "permissions": {"push": True}, "html_url": f"https://github.com/{full}", "id": 42})
        if path == f"/repos/{full}/branches/main":
            return self._send(200, {"name": "main", "protected": True})
        if m := re.fullmatch(rf"/repos/{full}/commits/([^/]+)", path):
            return self._send(200, {"sha": r.refs.get(m.group(1), m.group(1)), "commit": {"message": "Initial commit"}})
        if re.fullmatch(rf"/repos/{full}/git/trees/[^/]+", path):
            return self._send(200, {"tree": [{"path": p, "type": "blob"} for p in FILES]})
        if path == f"/repos/{full}/languages":
            return self._send(200, {"Python": 1200})
        if m := re.fullmatch(rf"/repos/{full}/contents/(.+)", path):
            c = FILES.get(m.group(1))
            if c is None:
                return self._send(404, {"message": "Not Found"})
            return self._send(200, {"encoding": "base64", "size": len(c), "content": base64.b64encode(c.encode()).decode()})
        if m := re.fullmatch(rf"/repos/{full}/git/ref/heads/(.+)", path):
            if m.group(1) not in r.refs:
                return self._send(404, {"message": "Not Found"})
            return self._send(200, {"object": {"sha": r.refs[m.group(1)]}})
        if m := re.fullmatch(rf"/repos/{full}/git/commits/([^/]+)", path):
            return self._send(200, {"sha": m.group(1), "tree": {"sha": _sha("tree:" + m.group(1))}})
        if path == f"/repos/{full}/pulls":
            return self._send(200, r.pulls)
        if re.fullmatch(rf"/repos/{full}/commits/[^/]+/check-runs", path):
            return self._send(200, {"check_runs": [{"name": "CI", "status": "completed", "conclusion": "success"}]})
        return self._send(404, {"message": f"Not Found {path}"})

    def _write(self, method):
        if not self._auth():
            return
        r, path = STATE["repo"], urlsplit(self.path).path
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        r.writes.append((method, path))
        full = "acme/shop"
        if path == f"/repos/{full}/git/blobs":
            sha = _sha(body["content"])
            r.blobs[sha] = body["content"]
            return self._send(201, {"sha": sha})
        if path == f"/repos/{full}/git/trees":
            sha = _sha(json.dumps(body, sort_keys=True))
            r.trees[sha] = body["tree"]
            return self._send(201, {"sha": sha})
        if path == f"/repos/{full}/git/commits":
            sha = _sha(json.dumps(body, sort_keys=True))
            r.commits[sha] = body
            return self._send(201, {"sha": sha})
        if path == f"/repos/{full}/git/refs":
            name = body["ref"].removeprefix("refs/heads/")
            if name == "main":
                return self._send(422, {"message": "protected"})
            if name in r.refs:
                return self._send(422, {"message": "Reference already exists"})
            r.refs[name] = body["sha"]
            return self._send(201, {"ref": body["ref"]})
        if m := re.fullmatch(rf"/repos/{full}/git/refs/heads/(.+)", path):
            if m.group(1) == "main":
                return self._send(422, {"message": "protected"})
            r.refs[m.group(1)] = body["sha"]
            return self._send(200, {})
        if path == f"/repos/{full}/pulls":
            if any(p["head"] == body["head"] for p in r.pulls):
                return self._send(422, {"message": "A pull request already exists"})
            n = len(r.pulls) + 1
            pr = {"number": n, "html_url": f"https://github.com/{full}/pull/{n}", "state": "open", **body}
            r.pulls.append(pr)
            return self._send(201, pr)
        return self._send(404, {"message": f"Not Found {path}"})

    def do_POST(self):  # noqa: N802
        self._write("POST")

    def do_PATCH(self):  # noqa: N802
        self._write("PATCH")


def start():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
