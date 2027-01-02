"""Run check: start the generated server in the preview sandbox and use it the way the app will.

Static checks can say the code looks right; only running it shows that the server installs, starts and answers.
QA calls this once the static and integrity checks pass. It starts a short-lived preview (same capped, isolated
containers as a customer preview), waits until the server answers, then:

  * calls the health route, if the server has one,
  * signs up a throwaway user through the server's own sign-up route and signs in with it, when the server has them.

Any failure becomes a release-blocking finding with the end of the build or server log, so the correction step can
fix the real cause. The preview is removed afterwards. When the preview service is not available the check is
reported as not run, never as passed.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import httpx

from ..config import get_settings
from ..db import SessionLocal
from ..models import AppPreview, Project
from . import integrity, preview
from .preview_plan import make_plan

AUTH_FIELDS = ("email", "password")


def _tail(text: str, n: int = 1800) -> str:
    text = (text or "").strip()
    return text[-n:] if len(text) > n else text


def _finding(file: str, message: str) -> dict:
    return {"check": "runs", "severity": "high", "file": file, "line": 1, "message": message}


def _route(routes: list[str], *words: str) -> str:
    for w in words:
        for r in sorted(routes, key=len):
            if "*" not in r and re.search(rf"/{w}$", r):
                return r
    return ""


def _signup_body(email: str, password: str) -> dict:
    return {"email": email, "password": password, "name": "ASF Run Check", "fullName": "ASF Run Check",
            "full_name": "ASF Run Check", "firstName": "ASF", "lastName": "Check", "first_name": "ASF",
            "last_name": "Check", "username": email.split("@")[0], "confirmPassword": password,
            "password_confirmation": password}


def smoke(base: str, key: str, routes: list[str], http: httpx.Client | None = None) -> list[str]:
    """Use the running server through the preview gateway. Returns problems in plain words (empty when it works)."""
    problems: list[str] = []
    c = http or httpx.Client(timeout=30, follow_redirects=True)
    c.cookies.set("asf_preview", key)
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    try:
        health = _route(routes, "health", "healthz")
        if health:
            r = c.get(base + health, headers=headers)
            if r.status_code >= 500 or r.status_code == 404:
                problems.append(f"GET {health} answered {r.status_code}: {r.text[:300]}")
        signup = _route(routes, "register", "signup", "sign-up")
        login = _route(routes, "login", "signin", "sign-in", "token")
        if signup:
            email = f"asf-check-{secrets.token_hex(4)}@example.com"
            password = "Check-" + secrets.token_urlsafe(12) + "9a"
            r = c.post(base + signup, headers=headers, content=json.dumps(_signup_body(email, password)))
            text = r.text[:400]
            if r.status_code >= 500 or r.status_code == 404:
                problems.append(f"Sign-up (POST {signup}) answered {r.status_code}: {text}")
            elif r.status_code >= 400:
                problems.append(f"Sign-up (POST {signup}) refused a valid new user ({email}) with {r.status_code}: "
                                f"{text}. A real person with these details must be able to sign up.")
            elif login:
                r2 = c.post(base + login, headers=headers, content=json.dumps({"email": email, "password": password,
                                                                              "username": email}))
                if r2.status_code >= 400:
                    problems.append(f"Sign-in (POST {login}) with the account just created answered {r2.status_code}: "
                                    f"{r2.text[:300]}")
    except httpx.HTTPError as e:
        problems.append(f"The running server could not be reached through the preview: {e}")
    finally:
        if http is None:
            c.close()
    return problems


def _runner(key: str) -> httpx.Client:
    return preview._client(key)


def run(project: Project, files: dict[str, str], timeout: int | None = None) -> dict:
    """{"status": passed|failed|not_run, "detail": str, "findings": [...]}."""
    s = get_settings()
    routes, server_files = integrity._server_routes(files)
    plan = make_plan(files, s.preview_public_url.rstrip("/"))
    if plan.backend is None:
        if routes or plan.problem.startswith("The server"):
            return {"status": "failed", "detail": plan.problem,
                    "findings": [_finding(sorted(server_files)[0] if server_files else "",
                                          f"The server cannot be started: {plan.problem or 'no start command found'}. "
                                          "Give it a package.json with a start script (or a FastAPI app with "
                                          "requirements.txt) so it can run.")]}
        return {"status": "not_run", "detail": "No server in this project", "findings": []}
    if plan.problem:
        return {"status": "failed", "detail": plan.problem,
                "findings": [_finding(f"{plan.backend.dir}/package.json".lstrip("/"), plan.problem)]}
    if not preview.enabled():
        return {"status": "not_run", "detail": "The preview service is not available, so the server was not started",
                "findings": []}
    key = secrets.token_hex(16)
    with SessionLocal() as db:  # the runner checks the preview with the platform, so the row must be committed first
        p = AppPreview(tenant_id=project.tenant_id, project_id=project.id, key=key, status="queued",
                       step="Run check by QA", plan={**plan.summary(), "purpose": "run_check"}, requested_by=None,
                       expires_at=datetime.now(timezone.utc) + timedelta(minutes=45))
        db.add(p)
        db.commit()
        pid = p.id
    backend_file = f"{plan.backend.dir}/package.json".lstrip("/") if plan.backend.kind == "node" else \
        (f"{plan.backend.dir}/main.py".lstrip("/"))
    result: dict = {"status": "failed", "detail": "", "findings": []}
    data: dict = {}
    try:
        bundle = preview._bundle(project, plan)
        with _runner(key) as c:
            r = c.post("/v1/previews", data={"key": key, "project": project.id, "plan": json.dumps(plan.runner_plan())},
                       files={"bundle": ("app.tar.gz", bundle, "application/gzip")})
            if r.status_code == 429:
                return {"status": "not_run", "detail": "No free preview slot; the server was not started", "findings": []}
            if r.status_code >= 400:
                return {"status": "not_run", "detail": f"The preview service refused the app ({r.status_code})",
                        "findings": []}
            deadline = time.time() + (timeout or s.run_check_timeout_seconds)
            data = r.json()
            while data.get("status") in ("queued", "building", "starting") and time.time() < deadline:
                time.sleep(8)
                data = c.get(f"/v1/previews/{key}").json()
        status = data.get("status")
        if status == "running":
            problems = smoke(s.preview_public_url.rstrip("/"), key, routes)
            if problems:
                result["findings"] = [_finding(backend_file, f"The server starts, but using it fails: {p}\n"
                                                             f"End of the server log:\n{_tail(data.get('app_log', ''))}")
                                      for p in problems]
                result["detail"] = "; ".join(problems)[:1000]
            else:
                result["status"] = "passed"
                result["detail"] = "The server installed, started and answered" + \
                    (" (sign-up and sign-in worked)" if _route(routes, "register", "signup", "sign-up") else "")
        elif status in ("queued", "building", "starting"):
            result["findings"] = [_finding(backend_file, f"The server did not finish starting in time (step: "
                                                         f"{data.get('step')}).\nEnd of the log:\n"
                                                         f"{_tail(data.get('app_log') or data.get('build_log', ''))}")]
            result["detail"] = "Did not start in time"
        else:
            log = data.get("app_log") or data.get("build_log") or ""
            result["findings"] = [_finding(backend_file, f"The server failed to {'install' if not data.get('app_log') else 'start'}: "
                                                         f"{data.get('error') or 'no reason given'}\nEnd of the log:\n{_tail(log)}")]
            result["detail"] = data.get("error") or "Failed to start"
    except (httpx.HTTPError, preview.PreviewError, ValueError) as e:
        return {"status": "not_run", "detail": f"The preview service could not be used: {e}"[:500], "findings": []}
    finally:
        try:
            with _runner(key) as c:
                c.delete(f"/v1/previews/{key}")
        except httpx.HTTPError:
            pass  # the runner removes it when it expires
        with SessionLocal() as db:
            row = db.get(AppPreview, pid)
            if row is not None:
                row.status, row.step = "stopped", "Run check finished"
                row.build_log, row.app_log = (data.get("build_log") or "")[-20000:], (data.get("app_log") or "")[-20000:]
                db.commit()
    return result
