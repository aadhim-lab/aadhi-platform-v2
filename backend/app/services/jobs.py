"""Background jobs: browser evidence capture, GitHub publication and deployment health checks."""
from __future__ import annotations

import contextlib
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..models import (
    BackgroundJob,
    Branch,
    Commit,
    Defect,
    Deployment,
    Project,
    ProjectAcceptanceCriterion,
    PullRequest,
    ReleaseRecord,
    Repository,
    RepositoryConnection,
    SecurityFinding,
    TestRun,
    VisualEvidence,
)
from ..netguard import UnsafeTarget, check_url, host_is_public, private_targets_allowed
from ..security import decrypt_secret
from . import mobile, preview, storage
from .github import GitHub, GitHubError

log = logging.getLogger("asf.jobs")
VIEWPORTS = {"desktop": (1440, 900), "tablet": (834, 1112), "mobile": (390, 844)}


class Retry(RuntimeError):
    pass


def capture(db: Session, job: BackgroundJob) -> dict:
    from playwright.sync_api import (
        sync_playwright,  # only installed in the worker image
    )

    project = db.get(Project, job.project_id)
    p = job.payload
    with contextlib.ExitStack() as stack:
        return _capture(db, job, project, p, stack, sync_playwright)


def _capture(db: Session, job: BackgroundJob, project: Project, p: dict, stack: contextlib.ExitStack,
             sync_playwright) -> dict:
    allow_private = False
    if p.get("workspace_file"):
        rel = storage.safe_rel_path(p["workspace_file"])
        local = stack.enter_context(storage.materialized_workspace(project.tenant_id, project.id))
        target = (local / rel).resolve()
        url, route, env = target.as_uri(), rel, "design-wireframe"
    else:
        url = p["url"]
        if not re.match(r"^https?://", url):
            raise ValueError("Only http(s) URLs can be captured")
        allow_private = private_targets_allowed(db, project.tenant_id)
        check_url(url, allow_private)
        route, env = p.get("route", "/"), p.get("environment", "preview")
    viewports = p.get("viewports") or list(VIEWPORTS)
    captured = []
    t0 = time.monotonic()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--disable-dev-shm-usage"])
        try:
            for vp in viewports:
                w, h = VIEWPORTS[vp]
                ctx = browser.new_context(viewport={"width": w, "height": h}, java_script_enabled=not p.get("workspace_file"),
                                          offline=bool(p.get("workspace_file")))
                page = ctx.new_page()
                if not p.get("workspace_file") and not allow_private:
                    _guard_page(page)
                resp = page.goto(url, wait_until="networkidle", timeout=45000)
                status_code = resp.status if resp else 0
                png = page.screenshot(full_page=True)
                ctx.close()
                art = storage.store_bytes(db, project.tenant_id, project.id, "screenshot",
                                          f"{vp}-{re.sub(r'[^a-zA-Z0-9]+', '-', route).strip('-') or 'root'}.png", png,
                                          mime="image/png", meta={"viewport": vp, "url": url if not p.get("workspace_file") else route})
                ev = VisualEvidence(tenant_id=project.tenant_id, project_id=project.id, artifact_id=art.id,
                                    url=url if not p.get("workspace_file") else f"workspace:{rel}", route=route,
                                    viewport=f"{vp} {w}x{h}", environment=env, commit_sha=p.get("commit_sha", ""),
                                    scenario=p.get("scenario", f"Render {route}"), phase=p.get("phase", "current"),
                                    result="captured" if (status_code in (0, 200) or 200 <= status_code < 400) else f"http_{status_code}")
                db.add(ev)
                captured.append(art.id)
        finally:
            browser.close()
    from ..models import UsageRecord

    db.add(UsageRecord(tenant_id=project.tenant_id, project_id=project.id, kind="browser_seconds",
                       quantity=round(time.monotonic() - t0, 1), unit="seconds", cost_usd=0.0, meta={"job": job.id}))
    return {"artifacts": captured}


def _guard_page(page) -> None:
    """Abort any browser request (redirects, sub-resources) that targets a non-public address."""
    from urllib.parse import urlsplit

    cache: dict[str, bool] = {}

    def handle(route):
        u = urlsplit(route.request.url)
        if u.scheme in ("data", "blob", "about"):
            return route.continue_()
        host = u.hostname or ""
        if host not in cache:
            cache[host] = u.scheme in ("http", "https") and host_is_public(host)
        return route.continue_() if cache[host] else route.abort("blockedbyclient")

    page.route("**/*", handle)


def _pr_body(db: Session, project: Project, rec: ReleaseRecord, files: list[str]) -> str:
    a = project.analysis or {}
    crit = db.scalars(select(ProjectAcceptanceCriterion).where(ProjectAcceptanceCriterion.project_id == project.id)).all()
    run = db.scalars(select(TestRun).where(TestRun.project_id == project.id).order_by(TestRun.created_at.desc())).first()
    sec = db.scalars(select(SecurityFinding).where(SecurityFinding.project_id == project.id, SecurityFinding.status == "open")).all()
    defects = db.scalars(select(Defect).where(Defect.project_id == project.id, Defect.status.in_(("open", "fixing")))).all()
    shots = db.scalars(select(VisualEvidence).where(VisualEvidence.project_id == project.id)).all()
    migrations = [f for f in files if "migration" in f.lower()]
    gates = "\n".join(f"- {'✅' if g['status'] == 'passed' else '⛔' if g['status'] == 'failed' else '⏳'} {g['label']}: {g['detail']}"
                      for g in rec.gates.get("gates", []))
    return f"""## Business requirement
{a.get('objective') or project.objective}

## Implementation summary
Generated by Autonomous Solutions Factory project **{project.name}** (`{project.id}`), release `{rec.version}`.

## Architecture decisions
{chr(10).join('- ' + f"{k}: {v}" for k, v in (a.get('architecture') or {}).items())}

## Files and modules changed
{len(files)} file(s):
{chr(10).join('- `' + f + '`' for f in files[:150])}

## Database migrations
{chr(10).join('- `' + m + '`' for m in migrations) or 'None'}

## Acceptance criteria
{chr(10).join(f'- **{c.code}** ({c.status}): {c.text}' for c in crit)}

## Test results
{f'Static validation: {run.passed} passed, {run.failed} failed, {run.skipped} not executable offline.' if run else 'No test run recorded.'}
Generated tests are included but have not been executed by ASF unless a sandbox worker is configured. CI on this repository is the source of truth.

## Security findings
{len(sec)} open finding(s): {', '.join(sorted({f.severity for f in sec})) or 'none'}.

## Screenshots
{len(shots)} visual evidence item(s) recorded in the ASF Results Gallery (wireframe renders are labelled as designs, not running software).

## Release gates
{gates}

## Outstanding risks
{chr(10).join('- ' + d.title for d in defects) or 'No open defects recorded.'}

## Deployment impact & rollback
Merging deploys nothing by itself. Rollback: revert this pull request. See `docs/RUNBOOK.md` for deployment and data recovery.

---
_Generated by Autonomous Solutions Factory_
"""


def publish(db: Session, job: BackgroundJob) -> dict:
    project = db.get(Project, job.project_id)
    rec = db.get(ReleaseRecord, job.payload["release_id"])
    repo = db.get(Repository, project.repository_id)
    conn = db.get(RepositoryConnection, repo.connection_id)
    gh = GitHub(decrypt_secret(conn.token_enc))
    files = storage.read_workspace(project.tenant_id, project.id, max_chars=20_000_000)
    files = {k: v for k, v in files.items() if not v.startswith("[truncated")}
    files.update(mobile.workflow_files(files))  # lets the customer's GitHub build the mobile app
    slug = re.sub(r"[^a-z0-9]+", "-", project.name.lower()).strip("-")[:40] or "project"
    branch = f"asf/{slug}-{project.id[:6]}"
    base = project.target_branch or repo.default_branch
    message = (f"feat({slug}): ASF release {rec.version}\n\nProject: {project.id}\nCorrelation: {project.correlation_id}\n"
               f"Files: {len(files)}\nRelease gates: {'passed' if rec.passed else 'blocked'}\n\nGenerated-by: Autonomous Solutions Factory")
    title, body = f"[ASF] {project.name} — release {rec.version}", _pr_body(db, project, rec, sorted(files))
    try:
        try:
            res = gh.publish(repo.full_name, base, branch, files, message, title, body)
        except GitHubError as e:
            # a token without the Workflows permission may not write .github/workflows: publish the code anyway
            if mobile.WORKFLOW_PATH not in files or e.status not in (403, 404, 422):
                raise
            files.pop(mobile.WORKFLOW_PATH)
            res = gh.publish(repo.full_name, base, branch, files, message, title, body)
            audit.notify(db, project.tenant_id, "Mobile build workflow was not published",
                         f"{repo.full_name}: the GitHub token may not write workflow files. Grant Workflows, Actions, "
                         "Secrets and Variables read & write, then publish again to enable mobile builds.",
                         link=f"/projects/{project.id}?tab=delivery", kind="blocker")
    except GitHubError as e:
        if e.status in (401, 403, 404):
            audit.notify(db, project.tenant_id, "GitHub publication needs access",
                         f"{repo.full_name}: {e}. Reconnect GitHub with contents and pull-request write permission.",
                         link=f"/projects/{project.id}?tab=repository", kind="blocker")
            raise
        raise Retry(str(e)) from e
    db.add(Branch(tenant_id=project.tenant_id, project_id=project.id, repository_id=repo.id, name=branch, base=base,
                  base_sha=res["base_sha"]))
    db.add(Commit(tenant_id=project.tenant_id, project_id=project.id, repository_id=repo.id, branch=branch,
                  sha=res["commit_sha"], message=message, files=sorted(files)[:500], status="pushed"))
    db.add(PullRequest(tenant_id=project.tenant_id, project_id=project.id, repository_id=repo.id, number=res["pr_number"],
                       title=f"[ASF] {project.name} — release {rec.version}", url=res["pr_url"], head=branch, base=base,
                       state=res["pr_state"]))
    audit.record(db, "git.published", tenant_id=project.tenant_id, actor_label="asf:publisher", resource_type="pull_request",
                 resource_id=str(res["pr_number"]), correlation_id=project.correlation_id,
                 data={"repo": repo.full_name, "branch": branch, "commit": res["commit_sha"]})
    audit.notify(db, project.tenant_id, f"Pull request opened: {repo.full_name}#{res['pr_number']}", res["pr_url"],
                 link=f"/projects/{project.id}?tab=repository", kind="success")
    return res


def health_check(db: Session, job: BackgroundJob) -> dict:
    dep = db.get(Deployment, job.payload["deployment_id"])
    url = dep.url.rstrip("/") + job.payload.get("path", "/")
    checks = []
    ok = True
    try:
        check_url(url, private_targets_allowed(db, dep.tenant_id))
    except UnsafeTarget as e:
        dep.health = {"url": url, "checks": [{"error": str(e)}], "healthy": False,
                      "checked_at": datetime.now(timezone.utc).isoformat()}
        dep.status = "failed"
        return dep.health
    for attempt in range(3):
        t0 = time.monotonic()
        try:
            r = httpx.get(url, timeout=15, follow_redirects=False)  # redirects are not followed (could point inward)
            checks.append({"attempt": attempt + 1, "status": r.status_code, "ms": int((time.monotonic() - t0) * 1000)})
            ok = 200 <= r.status_code < 400
        except httpx.HTTPError as e:
            checks.append({"attempt": attempt + 1, "error": type(e).__name__})
            ok = False
        if ok:
            break
        time.sleep(5)
    dep.health = {"url": url, "checks": checks, "healthy": ok, "checked_at": datetime.now(timezone.utc).isoformat()}
    dep.status = "live" if ok else "failed"
    audit.record(db, "deployment.verified" if ok else "deployment.verification_failed", tenant_id=dep.tenant_id,
                 actor_label="asf:health", resource_type="deployment", resource_id=dep.id, data=dep.health)
    audit.notify(db, dep.tenant_id, "Deployment healthy" if ok else "Deployment health check failed", url,
                 link=f"/projects/{dep.project_id}?tab=delivery", kind="success" if ok else "blocker")
    return dep.health


def analyse_job(db: Session, job: BackgroundJob) -> dict:
    """Refine a project's rule-based analysis with the model chain (local model first)."""
    from . import requirements
    from .runtime import record_usage

    project = db.get(Project, job.project_id)
    if project is None or not (project.analysis or {}).get("refining"):
        return {"skipped": "analysis no longer waiting for refinement"}
    text = requirements.requirement_text(db, project)
    analysis, usage = requirements.analyse(db, project.tenant_id, text, project.kind, project.name,
                                           requirements.repo_summary(db, project))
    db.refresh(project)
    if not (project.analysis or {}).get("refining") or project.status != "analysed":
        return {"skipped": "project was planned before refinement finished"}
    analysis["refining"] = False
    if usage:
        record_usage(db, project, None, usage["model"], usage["tokens_in"], usage["tokens_out"], usage["cost_usd"])
    requirements.apply_analysis(project, analysis)
    audit.record(db, "project.analysis_refined", tenant_id=project.tenant_id, actor_label="asf:analyst",
                 resource_type="project", resource_id=project.id, correlation_id=project.correlation_id,
                 data={"engine": analysis.get("engine"), "completeness": project.completeness})
    ok = str(analysis.get("engine", "")).startswith("model:")
    audit.notify(db, project.tenant_id,
                 f"Analysis ready for {project.name}" if ok else f"Model analysis unavailable for {project.name}; using rules",
                 analysis.get("engine_note", "") if not ok else f"Refined by {analysis['engine'][6:]}",
                 link=f"/projects/{project.id}", kind="success" if ok else "info")
    return {"engine": analysis.get("engine")}


def model_check(db: Session, job: BackgroundJob) -> dict:
    from .model_gateway import check_local_models

    return {"models": check_local_models()}


HANDLERS = {"capture": capture, "publish": publish, "health_check": health_check, "analyse": analyse_job,
            "mobile_build": mobile.build_job, "mobile_watch": mobile.watch_job,
            "model_check": model_check, "preview_start": preview.start_job, "preview_watch": preview.watch_job}


def _friendly_error(e: Exception) -> str:
    """One readable line for the UI; full details stay in the worker log."""
    msg = str(e)
    if "Executable doesn't exist" in msg or "playwright install" in msg or isinstance(e, ModuleNotFoundError):
        return "Screenshot browser is not available on this worker."
    if isinstance(e, UnsafeTarget):
        return f"Blocked: {msg}"
    first = (msg.strip().splitlines() or [""])[0]
    return audit.redact(f"{type(e).__name__}: {first}")[:300]


def run(db: Session, job: BackgroundJob) -> None:
    try:
        job.result = HANDLERS[job.kind](db, job) or {}
        job.status = "done"
        job.error = ""
    except mobile.Reschedule as e:
        db.commit()  # keep progress such as the run id
        job = db.get(BackgroundJob, job.id)
        job.status, job.attempts = "queued", max(0, job.attempts - 1)
        job.run_after = datetime.now(timezone.utc) + timedelta(seconds=e.seconds)
    except Retry as e:
        db.rollback()
        job = db.get(BackgroundJob, job.id)
        job.error = audit.redact(str(e))
        if job.attempts < job.max_attempts:
            job.status = "queued"
            job.run_after = datetime.now(timezone.utc) + timedelta(minutes=2 ** job.attempts)
        else:
            job.status = "failed"
    except Exception as e:  # noqa: BLE001
        log.warning("job.failed", extra={"job": job.id, "kind": job.kind, "error": audit.redact(str(e))[:2000]})
        db.rollback()
        job = db.get(BackgroundJob, job.id)
        job.error = _friendly_error(e)
        job.status = "queued" if job.attempts < job.max_attempts and job.kind != "publish" else "failed"
        job.run_after = datetime.now(timezone.utc) + timedelta(seconds=30 * job.attempts)
    if job.status == "failed" and job.kind in ("mobile_build", "mobile_watch"):
        mobile.job_gave_up(db, job)  # never leave the build "queued" forever, which would block the next one
    if job.status == "failed" and job.kind in ("preview_start", "preview_watch"):
        preview.gave_up(db, job)
    job.lease_until = None
    db.commit()
