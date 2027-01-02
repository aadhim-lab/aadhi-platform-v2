from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import many, to_dict
from ..db import get_db
from ..deps import Principal, get_project_for, require
from ..models import (
    AgentMessage,
    Approval,
    Artifact,
    Branch,
    Commit,
    Defect,
    Deployment,
    PullRequest,
    ReleaseRecord,
    Repository,
    RepositoryConnection,
    SecurityFinding,
    Task,
    TestRun,
    VisualEvidence,
    WorkflowCheckpoint,
    WorkflowRun,
)
from ..netguard import UnsafeTarget, check_url, private_targets_allowed
from ..security import decrypt_secret
from ..services import gates, orchestrator, runtime, storage
from ..services.github import GitHub, GitHubError

router = APIRouter(prefix="/projects/{project_id}", tags=["execution"])


class InterventionIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class CaptureIn(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    route: str = Field(default="/", max_length=500)
    environment: str = Field(default="preview", max_length=40)
    phase: str = Field(default="current")
    scenario: str = Field(default="", max_length=300)
    viewports: list[str] = Field(default_factory=lambda: ["desktop", "tablet", "mobile"])


class DefectPatch(BaseModel):
    status: str


class DeploymentIn(BaseModel):
    environment: str = Field(default="production", max_length=30)
    target: str = Field(default="docker_compose", max_length=60)
    notes: str = Field(default="", max_length=2000)


class DeploymentReport(BaseModel):
    url: str = Field(min_length=8, max_length=500)
    commit_sha: str = Field(default="", max_length=64)
    health_path: str = Field(default="/", max_length=200)


# --------------------------------------------------------------------------------------- run control
@router.post("/start")
def start(project_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    scope = db.scalars(select(Approval).where(Approval.project_id == proj.id, Approval.kind == "scope")
                       .order_by(Approval.created_at.desc())).first()
    if not scope or scope.status != "approved":
        raise HTTPException(409, "The scope approval must be approved before execution starts")
    if not db.scalars(select(Task.id).where(Task.project_id == proj.id)).first():
        raise HTTPException(409, "No plan exists yet")
    try:
        run = orchestrator.start(db, proj, p.user.id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    audit.record(db, "workflow.started", resource_type="project", resource_id=proj.id, **p.audit_kwargs())
    db.commit()
    orchestrator.signal()
    return to_dict(run)


@router.post("/pause")
def pause(project_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    if proj.status not in ("running", "blocked"):
        raise HTTPException(409, "Only a running or blocked project can be paused")
    orchestrator.pause(db, proj)
    audit.record(db, "workflow.paused", resource_type="project", resource_id=proj.id, **p.audit_kwargs())
    db.commit()
    return {"status": proj.status}


@router.post("/resume")
def resume(project_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    try:
        orchestrator.start(db, proj, p.user.id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    audit.record(db, "workflow.resumed", resource_type="project", resource_id=proj.id, **p.audit_kwargs())
    db.commit()
    orchestrator.signal()
    return {"status": proj.status}


@router.post("/improve")
def improve(project_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    """Fix and re-check: another correction round after the release gates blocked a delivery."""
    proj = get_project_for(db, p, project_id)
    try:
        res = runtime.improve(db, proj, p.user.id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    audit.record(db, "workflow.improve", resource_type="project", resource_id=proj.id, data=res, **p.audit_kwargs())
    db.commit()
    orchestrator.signal()
    return {"status": proj.status, **res}


@router.post("/cancel")
def cancel(project_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    if proj.status in ("delivered", "cancelled"):
        raise HTTPException(409, f"Project is already {proj.status}")
    orchestrator.cancel(db, proj)
    audit.record(db, "workflow.cancelled", resource_type="project", resource_id=proj.id, **p.audit_kwargs())
    db.commit()
    return {"status": proj.status}


@router.get("/runs")
def runs(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    rs = db.scalars(select(WorkflowRun).where(WorkflowRun.project_id == project_id).order_by(WorkflowRun.created_at.desc())).all()
    cps = db.scalars(select(WorkflowCheckpoint).where(WorkflowCheckpoint.project_id == project_id)
                     .order_by(WorkflowCheckpoint.created_at.desc()).limit(200)).all()
    return {"runs": many(rs), "checkpoints": many(cps)}


@router.get("/tasks/{task_id}")
def task_detail(project_id: str, task_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    t = db.get(Task, task_id)
    if not t or t.project_id != project_id:
        raise HTTPException(404, "Task not found")
    out = to_dict(t)
    out["output"] = {k: v for k, v in (t.output or {}).items() if k != "context_files"}
    out["messages"] = many(db.scalars(select(AgentMessage).where(AgentMessage.task_id == task_id)
                                      .order_by(AgentMessage.created_at).limit(500)))
    return out


@router.post("/tasks/{task_id}/retry")
def retry(project_id: str, task_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    t = db.get(Task, task_id)
    if not t or t.project_id != project_id or t.status not in ("blocked", "failed"):
        raise HTTPException(409, "Only blocked tasks can be retried")
    t.status, t.attempts, t.error = "ready", 0, ""
    if proj.status == "blocked":
        proj.status = "running"
        run = orchestrator.current_run(db, proj.id)
        if run:
            run.status = "running"
    audit.record(db, "task.retried", resource_type="task", resource_id=t.id, **p.audit_kwargs())
    db.commit()
    orchestrator.signal()
    return to_dict(t, exclude={"output", "input_context"})


@router.post("/tasks/{task_id}/intervene")
def intervene(project_id: str, task_id: str, body: InterventionIn, p: Principal = Depends(require("workflow.run")),
              db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    t = db.get(Task, task_id)
    if not t or t.project_id != project_id:
        raise HTTPException(404, "Task not found")
    notes = list((t.input_context or {}).get("human_notes", []))
    notes.append({"by": p.user.email, "at": datetime.now(timezone.utc).isoformat(), "message": body.message})
    t.input_context = {**(t.input_context or {}), "human_notes": notes}
    db.add(AgentMessage(tenant_id=t.tenant_id, project_id=project_id, task_id=t.id, kind="human", level="info",
                        content=f"{p.user.name}: {audit.redact(body.message)}"))
    audit.record(db, "task.intervention", resource_type="task", resource_id=t.id, **p.audit_kwargs())
    db.commit()
    return {"ok": True}


@router.get("/logs")
def logs(project_id: str, after: str | None = None, limit: int = 300, p: Principal = Depends(require("projects.view")),
         db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    stmt = select(AgentMessage).where(AgentMessage.project_id == project_id)
    if after:
        try:
            stmt = stmt.where(AgentMessage.created_at > datetime.fromisoformat(after))
        except ValueError:
            raise HTTPException(422, "after must be an ISO timestamp") from None
    rows = db.scalars(stmt.order_by(AgentMessage.created_at.desc()).limit(min(limit, 1000))).all()
    tasks = {t.id: t.key for t in db.scalars(select(Task).where(Task.project_id == project_id))}
    return [to_dict(m, extra={"task_key": tasks.get(m.task_id)}) for m in reversed(rows)]


# --------------------------------------------------------------------------------------- artifacts & workspace
@router.get("/artifacts")
def artifacts(project_id: str, kind: str | None = None, p: Principal = Depends(require("projects.view")),
              db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    stmt = select(Artifact).where(Artifact.project_id == project_id)
    if kind:
        stmt = stmt.where(Artifact.kind == kind)
    return many(db.scalars(stmt.order_by(Artifact.created_at.desc()).limit(500)))


@router.get("/artifacts/{artifact_id}/download")
def download(project_id: str, artifact_id: str, p: Principal = Depends(require("projects.view")),
             db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    a = db.get(Artifact, artifact_id)
    if not a or a.project_id != project_id or not storage.artifact_path_ok(a):
        raise HTTPException(404, "Artifact not found")
    return storage.artifact_response(a, inline=a.mime.startswith("image/"))


@router.get("/workspace")
def workspace_tree(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    return [{"path": rel, "size": size} for rel, size in storage.workspace_files(proj.tenant_id, proj.id)]


@router.get("/workspace/file")
def workspace_file(project_id: str, path: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    try:
        rel = storage.safe_rel_path(path)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    data = storage.read_workspace_file(proj.tenant_id, proj.id, rel)
    if data is None:
        raise HTTPException(404, "File not found")
    return {"path": rel, "content": data.decode("utf-8", errors="replace")[:500_000]}


@router.get("/package")
def package(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    rec = db.scalars(select(ReleaseRecord).where(ReleaseRecord.project_id == proj.id).order_by(ReleaseRecord.created_at.desc())).first()
    if not rec or not rec.package_artifact_id:
        raise HTTPException(404, "No release package yet")
    return download(project_id, rec.package_artifact_id, p, db)


# --------------------------------------------------------------------------------------- visual evidence
@router.get("/evidence")
def evidence(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    from ..models import BackgroundJob

    jobs = db.scalars(select(BackgroundJob).where(BackgroundJob.project_id == project_id, BackgroundJob.kind == "capture")
                      .order_by(BackgroundJob.created_at.desc()).limit(50)).all()
    return {"items": many(db.scalars(select(VisualEvidence).where(VisualEvidence.project_id == project_id)
                                     .order_by(VisualEvidence.captured_at.desc()))),
            "jobs": many(jobs)}


@router.post("/evidence/capture", status_code=202)
def capture(project_id: str, body: CaptureIn, p: Principal = Depends(require("projects.edit")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    try:
        check_url(body.url, private_targets_allowed(db, p.tenant_id))
    except UnsafeTarget as e:
        raise HTTPException(422, str(e)) from e
    if body.phase not in ("baseline", "after", "current"):
        raise HTTPException(422, "phase must be baseline, after or current")
    job = orchestrator.enqueue_job(db, p.tenant_id, "capture", body.model_dump(), proj.id)
    audit.record(db, "evidence.capture_requested", resource_type="job", resource_id=job.id, data={"url": body.url},
                 **p.audit_kwargs())
    db.commit()
    orchestrator.signal("jobs")
    return to_dict(job)


# --------------------------------------------------------------------------------------- QA & security
@router.get("/qa")
def qa(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    return {
        "test_runs": many(db.scalars(select(TestRun).where(TestRun.project_id == project_id).order_by(TestRun.created_at.desc()))),
        "defects": many(db.scalars(select(Defect).where(Defect.project_id == project_id).order_by(Defect.created_at.desc()))),
        "security_findings": many(db.scalars(select(SecurityFinding).where(SecurityFinding.project_id == project_id)
                                             .order_by(SecurityFinding.created_at.desc()).limit(500))),
        "readiness": gates.evaluate(db, proj),
    }


@router.patch("/defects/{defect_id}")
def patch_defect(project_id: str, defect_id: str, body: DefectPatch, p: Principal = Depends(require("qa.manage")),
                 db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    d = db.get(Defect, defect_id)
    if not d or d.project_id != project_id:
        raise HTTPException(404, "Defect not found")
    if body.status not in ("open", "fixing", "resolved", "wont_fix"):
        raise HTTPException(422, "Invalid status")
    if body.status == "wont_fix" and d.release_blocking and not p.can("approvals.decide"):
        raise HTTPException(403, "Waiving a release-blocking defect requires approval permission")
    d.status = body.status
    audit.record(db, "defect.updated", resource_type="defect", resource_id=d.id, data={"status": body.status},
                 **p.audit_kwargs())
    db.commit()
    return to_dict(d)


# --------------------------------------------------------------------------------------- repository
@router.get("/repository")
def repository(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    repo = db.get(Repository, proj.repository_id) if proj.repository_id else None
    from ..models import BackgroundJob

    pub = db.scalars(select(BackgroundJob).where(BackgroundJob.project_id == project_id, BackgroundJob.kind == "publish")
                     .order_by(BackgroundJob.created_at.desc())).first()
    return {
        "repository": to_dict(repo, exclude={"discovery"}, extra={"discovery": {k: v for k, v in (repo.discovery or {}).items()
                                                                               if k != "path_sample"}}) if repo else None,
        "branches": many(db.scalars(select(Branch).where(Branch.project_id == project_id))),
        "commits": many(db.scalars(select(Commit).where(Commit.project_id == project_id).order_by(Commit.created_at.desc()))),
        "pull_requests": many(db.scalars(select(PullRequest).where(PullRequest.project_id == project_id))),
        "publication": to_dict(pub) if pub else None,
    }


@router.post("/repository/refresh")
def refresh_checks(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    repo = db.get(Repository, proj.repository_id) if proj.repository_id else None
    if not repo:
        raise HTTPException(409, "No repository connected")
    gh = GitHub(decrypt_secret(db.get(RepositoryConnection, repo.connection_id).token_enc))
    for pr in db.scalars(select(PullRequest).where(PullRequest.project_id == project_id)):
        try:
            data = gh.get(f"/repos/{repo.full_name}/pulls/{pr.number}")
            pr.state = "merged" if data.get("merged") else data.get("state", pr.state)
            pr.checks = gh.checks(repo.full_name, data["head"]["sha"])
        except GitHubError as e:
            pr.checks = {"error": str(e)}
    db.commit()
    return many(db.scalars(select(PullRequest).where(PullRequest.project_id == project_id)))


# --------------------------------------------------------------------------------------- delivery
@router.get("/delivery")
def delivery(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    return {
        "releases": many(db.scalars(select(ReleaseRecord).where(ReleaseRecord.project_id == project_id)
                                    .order_by(ReleaseRecord.created_at.desc()))),
        "deployments": many(db.scalars(select(Deployment).where(Deployment.project_id == project_id)
                                       .order_by(Deployment.created_at.desc()))),
        "gates": gates.evaluate(db, proj, for_production=True),
        "documents": [a for a in storage.read_workspace(proj.tenant_id, proj.id, 2_000_000) if a.lower().endswith(".md")],
    }


@router.post("/deployments", status_code=201)
def prepare_deployment(project_id: str, body: DeploymentIn, p: Principal = Depends(require("deploy.execute")),
                       db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    rec = db.scalars(select(ReleaseRecord).where(ReleaseRecord.project_id == proj.id).order_by(ReleaseRecord.created_at.desc())).first()
    if not rec:
        raise HTTPException(409, "No release package exists yet")
    prev = db.scalars(select(Deployment).where(Deployment.project_id == proj.id, Deployment.status == "live")
                      .order_by(Deployment.created_at.desc())).first()
    dep = Deployment(tenant_id=p.tenant_id, project_id=proj.id, environment=body.environment, target=body.target,
                     status="awaiting_approval", manifest={"release": rec.version, "notes": body.notes},
                     rollback_ref=f"deployment:{prev.id}" if prev else "")
    db.add(dep)
    db.flush()
    ap = Approval(tenant_id=p.tenant_id, project_id=proj.id, kind="deployment", risk="high" if body.environment == "production" else "medium",
                  title=f"Deploy release {rec.version} to {body.environment}",
                  summary=("Release gates passed." if rec.passed else "WARNING: release gates did not all pass.")
                  + f" Target: {body.target}. Rollback: {dep.rollback_ref or 'first deployment — remove release'}.",
                  payload={"deployment_id": dep.id, "release": rec.version, "gates_passed": rec.passed},
                  requested_by=p.user.email)
    db.add(ap)
    db.flush()
    dep.approval_id = ap.id
    audit.record(db, "deployment.prepared", resource_type="deployment", resource_id=dep.id, **p.audit_kwargs())
    db.commit()
    return to_dict(dep)


@router.post("/deployments/{deployment_id}/report")
def report_deployment(project_id: str, deployment_id: str, body: DeploymentReport,
                      p: Principal = Depends(require("deploy.execute")), db: Session = Depends(get_db)):
    """Record where an approved release was deployed and verify it with health checks before calling it live."""
    get_project_for(db, p, project_id)
    dep = db.get(Deployment, deployment_id)
    if not dep or dep.project_id != project_id:
        raise HTTPException(404, "Deployment not found")
    ap = db.get(Approval, dep.approval_id) if dep.approval_id else None
    if not ap or ap.status != "approved":
        raise HTTPException(409, "Deployment has not been approved")
    try:
        check_url(body.url, private_targets_allowed(db, p.tenant_id))
    except UnsafeTarget as e:
        raise HTTPException(422, str(e)) from e
    dep.url, dep.commit_sha, dep.status = body.url, body.commit_sha, "verifying"
    orchestrator.enqueue_job(db, p.tenant_id, "health_check", {"deployment_id": dep.id, "path": body.health_path}, project_id)
    orchestrator.enqueue_job(db, p.tenant_id, "capture", {"url": body.url, "environment": dep.environment, "phase": "current",
                                                          "scenario": f"Deployed release {dep.manifest.get('release')}",
                                                          "commit_sha": body.commit_sha}, project_id)
    audit.record(db, "deployment.reported", resource_type="deployment", resource_id=dep.id, data={"url": body.url},
                 **p.audit_kwargs())
    db.commit()
    orchestrator.signal("jobs")
    return to_dict(dep)


@router.post("/deployments/{deployment_id}/rollback")
def rollback(project_id: str, deployment_id: str, p: Principal = Depends(require("deploy.execute")),
             db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    dep = db.get(Deployment, deployment_id)
    if not dep or dep.project_id != project_id:
        raise HTTPException(404, "Deployment not found")
    dep.status = "rolled_back"
    audit.record(db, "deployment.rolled_back", resource_type="deployment", resource_id=dep.id,
                 data={"rollback_ref": dep.rollback_ref}, **p.audit_kwargs())
    db.commit()
    return to_dict(dep, extra={"instructions": "Redeploy the previous release package"
                               + (f" ({dep.rollback_ref})" if dep.rollback_ref else "")
                               + " and follow docs/RUNBOOK.md for data recovery. New customer data is never deleted automatically."})
