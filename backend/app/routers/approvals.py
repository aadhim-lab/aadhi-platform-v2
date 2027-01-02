from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import to_dict
from ..db import get_db
from ..deps import Principal, require
from ..models import Approval, Deployment, Project
from ..services import mobile, orchestrator

router = APIRouter(prefix="/approvals", tags=["approvals"])


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    comment: str = Field(default="", max_length=2000)


@router.get("")
def list_approvals(status: str | None = None, project_id: str | None = None,
                   p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    stmt = select(Approval).where(Approval.tenant_id == p.tenant_id)
    if status:
        stmt = stmt.where(Approval.status == status)
    if project_id:
        stmt = stmt.where(Approval.project_id == project_id)
    names = {x.id: x.name for x in db.scalars(select(Project).where(Project.tenant_id == p.tenant_id))}
    return [to_dict(a, extra={"project_name": names.get(a.project_id)})
            for a in db.scalars(stmt.order_by(Approval.created_at.desc()).limit(300))]


@router.post("/{approval_id}/decide")
def decide(approval_id: str, body: DecisionIn, p: Principal = Depends(require("approvals.decide")),
           db: Session = Depends(get_db)):
    a = db.get(Approval, approval_id)
    if not a or a.tenant_id != p.tenant_id:
        raise HTTPException(404, "Approval not found")
    if a.status != "pending":
        raise HTTPException(409, f"Approval already {a.status}")
    if a.kind in ("deployment", "store_release") and not p.can("deploy.execute"):
        raise HTTPException(403, "Deployment approvals need deployment permission")
    a.status, a.comment = body.decision, body.comment
    a.decided_by, a.decided_at = p.user.id, datetime.now(timezone.utc)
    proj = db.get(Project, a.project_id)
    if a.kind == "scope":
        if body.decision == "approved" and proj.status in ("planned", "analysed", "paused", "approved"):
            proj.status = "approved" if proj.status != "paused" else "paused"
        elif body.decision == "rejected":
            proj.status = "analysed"
    elif a.kind == "budget" and body.decision == "approved":
        proj.budget_usd = float(a.payload.get("proposed_budget", proj.budget_usd * 1.5))
        if proj.status == "paused":
            orchestrator.start(db, proj, p.user.id)
    elif a.kind == "deployment":
        dep = db.get(Deployment, a.payload.get("deployment_id"))
        if dep:
            dep.status = "approved" if body.decision == "approved" else "rejected"
    elif a.kind == "store_release":
        mobile.decide_store_release(db, a, body.decision == "approved")
    audit.record(db, f"approval.{body.decision}", resource_type="approval", resource_id=a.id,
                 data={"kind": a.kind, "comment": body.comment}, **p.audit_kwargs())
    db.commit()
    orchestrator.signal()
    return to_dict(a)
