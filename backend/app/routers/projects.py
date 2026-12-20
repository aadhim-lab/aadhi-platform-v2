from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import many, to_dict
from ..config import get_settings
from ..db import get_db
from ..deps import Principal, get_project_for, require
from ..models import (
    Agent,
    AgentAssignment,
    Approval,
    ArchitectureDecision,
    IdempotencyRecord,
    Milestone,
    Project,
    ProjectAcceptanceCriterion,
    ProjectAssumption,
    ProjectPlan,
    ProjectRequirement,
    Repository,
    Task,
    TaskDependency,
    Tenant,
    UsageRecord,
)
from ..services import model_gateway, planner, requirements, storage
from ..services.orchestrator import enqueue_job

router = APIRouter(prefix="/projects", tags=["projects"])

KINDS = ("new_product", "enhancement", "defect", "new_domain")


class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    kind: str = Field(default="new_product")
    requirement: str = Field(default="", max_length=200_000)
    urls: list[str] = Field(default_factory=list, max_length=20)
    repository_id: str | None = None
    budget_usd: float = Field(default=50.0, ge=1, le=100_000)
    delivery_policy: str = Field(default="pr_first")
    target_branch: str = Field(default="", max_length=200)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    budget_usd: float | None = Field(default=None, ge=1, le=100_000)
    repository_id: str | None = None
    target_branch: str | None = None
    delivery_policy: str | None = None


class RequirementIn(BaseModel):
    source: str = Field(default="text")
    content: str = Field(default="", max_length=200_000)
    reference: str = Field(default="", max_length=1000)


class CriterionIn(BaseModel):
    text: str = Field(min_length=3, max_length=2000)
    priority: str = "must"


def project_summary(db: Session, p: Project) -> dict:
    counts = dict(db.execute(select(Task.status, func.count()).where(Task.project_id == p.id).group_by(Task.status)).all())
    pending = db.scalar(select(func.count()).select_from(Approval).where(Approval.project_id == p.id,
                                                                         Approval.status == "pending")) or 0
    repo = db.get(Repository, p.repository_id) if p.repository_id else None
    return to_dict(p, exclude={"analysis"}, extra={
        "task_counts": counts, "pending_approvals": pending,
        "repository": {"id": repo.id, "full_name": repo.full_name} if repo else None,
        "completeness_detail": (p.analysis or {}).get("completeness"),
        "domains": (p.analysis or {}).get("domains", []),
    })


def _validate_repo(db: Session, principal: Principal, repo_id: str | None) -> None:
    if repo_id:
        r = db.get(Repository, repo_id)
        if not r or r.tenant_id != principal.tenant_id:
            raise HTTPException(400, "Repository not found in this organisation")


@router.get("")
def list_projects(status: str | None = None, q: str | None = None, p: Principal = Depends(require("projects.view")),
                  db: Session = Depends(get_db)):
    stmt = select(Project).where(Project.tenant_id == p.tenant_id)
    if status:
        stmt = stmt.where(Project.status == status)
    else:
        stmt = stmt.where(Project.status != "archived")
    if q:
        stmt = stmt.where(Project.name.ilike(f"%{q[:100]}%"))
    return [project_summary(db, x) for x in db.scalars(stmt.order_by(Project.updated_at.desc()).limit(200))]


@router.post("", status_code=201)
def create_project(body: ProjectIn, p: Principal = Depends(require("projects.create")), db: Session = Depends(get_db),
                   idempotency_key: str | None = Header(default=None)):
    if idempotency_key:
        key = f"{p.tenant_id}:{idempotency_key[:100]}"
        prev = db.get(IdempotencyRecord, key)
        if prev:
            return JSONResponse(prev.response, status_code=prev.status_code)
    if body.kind not in KINDS:
        raise HTTPException(422, f"kind must be one of {', '.join(KINDS)}")
    if body.delivery_policy not in ("pr_first", "direct_branch", "approved_release"):
        raise HTTPException(422, "Invalid delivery policy")
    if body.delivery_policy != "pr_first" and not p.can("tenant.manage"):
        raise HTTPException(403, "Only organisation administrators may select direct push policies")
    _validate_repo(db, p, body.repository_id)
    tenant = db.get(Tenant, p.tenant_id)
    if tenant and tenant.plan == "trial":
        limit = get_settings().trial_max_projects
        n = db.scalar(select(func.count()).select_from(Project).where(Project.tenant_id == p.tenant_id,
                                                                      Project.status != "archived"))
        if n >= limit:
            raise HTTPException(403, f"Trial organisations can have up to {limit} projects. Contact us to upgrade.")
    proj = Project(tenant_id=p.tenant_id, name=body.name, kind=body.kind, objective=body.requirement[:5000],
                   budget_usd=body.budget_usd, delivery_policy=body.delivery_policy, target_branch=body.target_branch,
                   repository_id=body.repository_id, created_by=p.user.id, status="draft")
    db.add(proj)
    db.flush()
    if body.requirement.strip():
        db.add(ProjectRequirement(tenant_id=p.tenant_id, project_id=proj.id, source="text", content=body.requirement))
    for u in body.urls:
        if u.startswith(("http://", "https://")):
            db.add(ProjectRequirement(tenant_id=p.tenant_id, project_id=proj.id, source="url", reference=u[:1000]))
    audit.record(db, "project.created", resource_type="project", resource_id=proj.id, data={"kind": body.kind},
                 **p.audit_kwargs())
    db.flush()
    payload = project_summary(db, proj)
    if idempotency_key:
        db.add(IdempotencyRecord(key=f"{p.tenant_id}:{idempotency_key[:100]}", tenant_id=p.tenant_id,
                                 endpoint="POST /projects", status_code=201, response=payload))
    db.commit()
    return payload


@router.get("/{project_id}")
def get_project(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    return project_summary(db, proj) | {"analysis": proj.analysis}


@router.patch("/{project_id}")
def update_project(project_id: str, body: ProjectPatch, p: Principal = Depends(require("projects.edit")),
                   db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    data = body.model_dump(exclude_unset=True)
    if "repository_id" in data:
        _validate_repo(db, p, data["repository_id"])
    if data.get("delivery_policy") and data["delivery_policy"] != "pr_first" and not p.can("tenant.manage"):
        raise HTTPException(403, "Only organisation administrators may select direct push policies")
    if "budget_usd" in data and data["budget_usd"] != proj.budget_usd and not p.can("approvals.decide"):
        raise HTTPException(403, "Budget changes require approval permission")
    for k, v in data.items():
        setattr(proj, k, v)
    audit.record(db, "project.updated", resource_type="project", resource_id=proj.id, data=data, **p.audit_kwargs())
    db.commit()
    return project_summary(db, proj)


# --------------------------------------------------------------------------------------- requirements
@router.get("/{project_id}/requirements")
def list_requirements(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    return many(db.scalars(select(ProjectRequirement).where(ProjectRequirement.project_id == project_id)
                           .order_by(ProjectRequirement.created_at)))


@router.post("/{project_id}/requirements", status_code=201)
def add_requirement(project_id: str, body: RequirementIn, p: Principal = Depends(require("projects.edit")),
                    db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    if body.source not in ("text", "url"):
        raise HTTPException(422, "source must be text or url")
    if body.source == "url" and not body.reference.startswith(("http://", "https://")):
        raise HTTPException(422, "A valid http(s) URL is required")
    r = ProjectRequirement(tenant_id=p.tenant_id, project_id=proj.id, source=body.source, content=body.content,
                           reference=body.reference)
    db.add(r)
    _scope_changed(db, proj, p)
    db.commit()
    return to_dict(r)


def _extract_text(name: str, data: bytes) -> str:
    lower = name.lower()
    try:
        if lower.endswith((".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml", ".html", ".sql")):
            return data.decode("utf-8", errors="replace")
        if lower.endswith(".pdf"):
            from pypdf import PdfReader

            return "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages[:200])
        if lower.endswith((".docx", ".pptx", ".xlsx")):
            out = []
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for n in z.namelist():
                    if (n.startswith(("word/document", "ppt/slides/slide", "xl/sharedStrings")) and n.endswith(".xml")):
                        root = ElementTree.fromstring(z.read(n))
                        out.append(" ".join(t.text for t in root.iter() if t.text and t.text.strip()))
            return "\n".join(out)
    except Exception:  # noqa: BLE001 - unreadable documents are kept as references
        return ""
    return ""


@router.post("/{project_id}/uploads", status_code=201)
async def upload(project_id: str, file: UploadFile = File(...), p: Principal = Depends(require("projects.edit")),
                 db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File exceeds {get_settings().max_upload_mb} MB")
    name = (file.filename or "upload")[-200:]
    allowed = (".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".png", ".jpg",
               ".jpeg", ".webp", ".gif", ".xml", ".html", ".sql")
    if not name.lower().endswith(allowed):
        raise HTTPException(415, "Unsupported file type")
    art = storage.store_bytes(db, p.tenant_id, proj.id, "upload", name, data, mime=file.content_type)
    text = _extract_text(name, data)
    r = ProjectRequirement(tenant_id=p.tenant_id, project_id=proj.id, source="file", content=text[:200_000],
                           reference=name, artifact_id=art.id)
    db.add(r)
    _scope_changed(db, proj, p)
    audit.record(db, "requirement.uploaded", resource_type="artifact", resource_id=art.id, data={"name": name},
                 **p.audit_kwargs())
    db.commit()
    return to_dict(r, extra={"extracted_chars": len(text)})


def _scope_changed(db: Session, proj: Project, p: Principal) -> None:
    """Never silently change approved scope: new input after approval needs re-analysis and a change request."""
    if proj.status in ("approved", "running", "paused", "blocked"):
        db.add(Approval(tenant_id=proj.tenant_id, project_id=proj.id, kind="scope", risk="medium",
                        title="Change request: requirement updated after approval",
                        summary="New requirement input was added. Re-run analysis and approve the revised scope.",
                        requested_by=p.user.email))
        if proj.status == "running":
            proj.status = "paused"


# --------------------------------------------------------------------------------------- analysis & planning
ARCHIVABLE = ("draft", "analysed", "planned", "cancelled", "delivered", "release_blocked")


@router.post("/{project_id}/archive")
def archive(project_id: str, p: Principal = Depends(require("projects.edit")), db: Session = Depends(get_db)):
    """Hide a finished or abandoned project. Its records, artifacts and audit trail are kept."""
    proj = get_project_for(db, p, project_id)
    if proj.status not in ARCHIVABLE:
        raise HTTPException(409, "Only draft, planned, cancelled or finished projects can be archived. Cancel it first.")
    db.execute(Approval.__table__.update().where(Approval.project_id == proj.id, Approval.status == "pending")
               .values(status="superseded"))
    proj.status = "archived"
    audit.record(db, "project.archived", resource_type="project", resource_id=proj.id, **p.audit_kwargs())
    db.commit()
    return project_summary(db, proj)


@router.post("/{project_id}/analyse")
def analyse(project_id: str, p: Principal = Depends(require("projects.edit")), db: Session = Depends(get_db)):
    """Instant rule-based analysis; a model refinement runs in the background when a model is available."""
    proj = get_project_for(db, p, project_id)
    if proj.status in ("running",):
        raise HTTPException(409, "Pause execution before re-analysing")
    text = requirements.requirement_text(db, proj)
    if len(text.strip()) < 20:
        raise HTTPException(422, "Add a requirement (at least a few sentences) before analysis")
    analysis, _ = requirements.analyse(db, p.tenant_id, text, proj.kind, proj.name,
                                       requirements.repo_summary(db, proj), use_model=False)
    try:
        model_gateway.resolve_chain(db, p.tenant_id, "general")
        model_ready = True
    except model_gateway.ModelUnavailable as e:
        model_ready = False
        analysis["engine_note"] = str(e)
    if model_ready:
        analysis["refining"] = True
        job = enqueue_job(db, p.tenant_id, "analyse", {}, project_id=proj.id, max_attempts=2)
        analysis["refine_job"] = job.id
    requirements.apply_analysis(proj, analysis)
    proj.status = "analysed"
    audit.record(db, "project.analysed", resource_type="project", resource_id=proj.id,
                 data={"engine": analysis.get("engine"), "completeness": proj.completeness, "refining": model_ready},
                 **p.audit_kwargs())
    db.commit()
    return {"analysis": analysis, "project": project_summary(db, proj)}


@router.post("/{project_id}/plan")
def plan(project_id: str, use_rules: bool = False, p: Principal = Depends(require("projects.edit")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    if proj.status not in ("analysed", "planned", "approved"):
        raise HTTPException(409, "Analyse the requirement before planning (and pause any execution)")
    if (proj.analysis or {}).get("refining") and not use_rules:
        raise HTTPException(409, "The AI model is still refining the analysis. Plan when it finishes, "
                                 "or plan now with the rule-based analysis.")
    if proj.kind in ("enhancement", "defect") and not proj.repository_id:
        what = "an enhancement" if proj.kind == "enhancement" else "a defect fix"
        raise HTTPException(409, f"Planning {what} needs the existing code. Connect GitHub under Integrations, "
                                 "then select the repository on this project.")
    if (proj.analysis or {}).get("refining"):
        proj.analysis = {**proj.analysis, "refining": False, "refine_skipped": True}
    result = planner.materialise_plan(db, proj)
    a = proj.analysis or {}
    comp = a.get("completeness", {})
    risky = [x for x in a.get("assumptions", []) if isinstance(x, dict) and x.get("risk") in ("medium", "high")]
    db.execute(Approval.__table__.update().where(Approval.project_id == proj.id, Approval.kind == "scope",
                                                 Approval.status == "pending").values(status="superseded"))
    db.add(Approval(
        tenant_id=p.tenant_id, project_id=proj.id, kind="scope",
        risk="high" if comp.get("missing_critical") else ("medium" if risky else "low"),
        title=f"Approve scope, plan and estimate for {proj.name}",
        summary=(f"{result['tasks']} tasks, team of {result['agents']} agents, estimated model cost "
                 f"${result['estimate']['cost_range_usd'][0]}–${result['estimate']['cost_range_usd'][1]}. "
                 + (f"Missing critical information: {', '.join(comp['missing_critical'])}. " if comp.get("missing_critical") else "")
                 + (f"{len(risky)} assumption(s) need confirmation." if risky else "")),
        payload={"estimate": result["estimate"], "missing_critical": comp.get("missing_critical", []),
                 "assumptions": risky},
        requested_by="planner"))
    audit.record(db, "project.planned", resource_type="project", resource_id=proj.id, data=result, **p.audit_kwargs())
    db.commit()
    return result


@router.get("/{project_id}/scope")
def scope(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    q = lambda m, order: many(db.scalars(select(m).where(m.project_id == project_id).order_by(order)))  # noqa: E731
    plan_row = db.scalars(select(ProjectPlan).where(ProjectPlan.project_id == project_id)
                          .order_by(ProjectPlan.version.desc())).first()
    return {
        "criteria": q(ProjectAcceptanceCriterion, ProjectAcceptanceCriterion.code),
        "assumptions": q(ProjectAssumption, ProjectAssumption.created_at),
        "decisions": q(ArchitectureDecision, ArchitectureDecision.number),
        "plan": to_dict(plan_row) if plan_row else None,
    }


@router.post("/{project_id}/criteria", status_code=201)
def add_criterion(project_id: str, body: CriterionIn, p: Principal = Depends(require("projects.edit")),
                  db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    n = db.scalar(select(func.count()).select_from(ProjectAcceptanceCriterion)
                  .where(ProjectAcceptanceCriterion.project_id == proj.id)) or 0
    c = ProjectAcceptanceCriterion(tenant_id=p.tenant_id, project_id=proj.id, code=f"AC-{n + 1:02d}", text=body.text,
                                   priority=body.priority)
    db.add(c)
    _scope_changed(db, proj, p)
    db.commit()
    return to_dict(c)


@router.get("/{project_id}/team")
def team(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    coordinating = {"running": "working", "delivered": "done", "release_blocked": "done", "blocked": "blocked"}
    out = []
    for a in db.scalars(select(AgentAssignment).where(AgentAssignment.project_id == project_id)):
        agent = db.get(Agent, a.agent_id)
        tasks = db.scalars(select(Task).where(Task.project_id == project_id, Task.agent_id == a.agent_id)).all()
        running = [t.key for t in tasks if t.status == "running"]
        out.append(to_dict(a, extra={
            "agent": {"id": agent.id, "key": agent.key, "name": agent.name, "color": agent.color,
                      "description": agent.description},
            "tasks": [{"id": t.id, "key": t.key, "title": t.title, "status": t.status} for t in tasks],
            # agents without tasks of their own (the orchestrator) follow the project's state
            "state": (coordinating.get(proj.status, "waiting") if not tasks else
                      "working" if running else ("done" if all(t.status == "done" for t in tasks) else
                                                 ("blocked" if any(t.status == "blocked" for t in tasks) else "waiting"))),
            "cost_usd": round(sum(t.cost_usd for t in tasks), 4),
        }))
    return out


@router.get("/{project_id}/graph")
def graph(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    tasks = db.scalars(select(Task).where(Task.project_id == project_id).order_by(Task.position, Task.created_at)).all()
    ids = [t.id for t in tasks]
    deps = db.scalars(select(TaskDependency).where(TaskDependency.task_id.in_(ids))).all() if ids else []
    milestones = many(db.scalars(select(Milestone).where(Milestone.project_id == project_id).order_by(Milestone.position)))
    agents = {a.id: {"name": a.name, "color": a.color, "key": a.key} for a in db.scalars(select(Agent))}
    return {
        "milestones": milestones,
        "tasks": [to_dict(t, exclude={"output", "input_context"}, extra={
            "agent": agents.get(t.agent_id), "summary": str((t.output or {}).get("summary", ""))[:600],
            "files": (t.output or {}).get("files", [])[:50],
            "cycles": (t.input_context or {}).get("cycles", 0)}) for t in tasks],
        "edges": [{"from": d.depends_on_id, "to": d.task_id} for d in deps],
    }


@router.get("/{project_id}/costs")
def costs(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    rows = db.execute(select(UsageRecord.kind, func.sum(UsageRecord.quantity), func.sum(UsageRecord.cost_usd))
                      .where(UsageRecord.project_id == project_id).group_by(UsageRecord.kind)).all()
    plan_row = db.scalars(select(ProjectPlan).where(ProjectPlan.project_id == project_id)).first()
    return {"budget_usd": proj.budget_usd, "spent_usd": proj.spent_usd,
            "estimate": plan_row.estimate if plan_row else None,
            "by_kind": [{"kind": k, "quantity": q, "cost_usd": round(c or 0, 4)} for k, q, c in rows]}
