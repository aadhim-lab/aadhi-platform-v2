"""App previews: a temporary link to the running app, before anything is pushed to GitHub."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Principal, get_project_for, require
from ..models import AppPreview
from ..services import preview

router = APIRouter(tags=["previews"])
P = "/projects/{project_id}/previews"


class VerifyIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9]{32}$")
    signature: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.post("/previews/verify")
def verify(body: VerifyIn, db: Session = Depends(get_db)):
    """Called by the preview runner to check that a request really comes from this platform."""
    if not preview.verify(db, body.key, body.signature):
        raise HTTPException(403, "Not a live preview signed by this platform")
    return {"ok": True}


@router.get(P + "/latest")
def latest(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    pv = preview.latest(db, project_id)
    return {"enabled": preview.enabled(), "preview": preview.public(pv) if pv else None}


@router.post(P, status_code=202)
def start(project_id: str, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    project = get_project_for(db, p, project_id)
    try:
        pv = preview.start(db, project, p.user.id)
    except preview.PreviewError as e:
        raise HTTPException(422, str(e)) from None
    db.commit()
    return preview.public(pv)


@router.delete(P + "/{preview_id}")
def stop(project_id: str, preview_id: str, p: Principal = Depends(require("workflow.run")),
         db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    pv = db.get(AppPreview, preview_id)
    if pv is None or pv.project_id != project_id:
        raise HTTPException(404, "Preview not found")
    preview.stop(db, pv)
    audit.record(db, "preview.stopped", resource_type="app_preview", resource_id=pv.id, **p.audit_kwargs())
    db.commit()
    return preview.public(pv)
