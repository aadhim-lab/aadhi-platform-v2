"""Customer system connections (external databases, app integrations, store accounts) and mobile app delivery."""
from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from jwt import PyJWTError
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import to_dict
from ..db import get_db
from ..deps import Principal, get_project_for, require
from ..models import Artifact, BackgroundJob, MobileBuild, ProjectConnection, ReleaseRecord
from ..netguard import private_targets_allowed
from ..services import connections as conn_svc
from ..services import mobile, storage

router = APIRouter(tags=["mobile"])
P = "/projects/{project_id}"


class ConnectionIn(BaseModel):
    kind: str = Field(max_length=40)
    name: str = Field(default="default", min_length=1, max_length=80, pattern=r"^[A-Za-z0-9 _.-]+$")
    config: dict[str, str | int | bool] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)


class BuildIn(BaseModel):
    platform: str = Field(pattern="^(android|ios)$")
    purpose: str = Field(default="test", pattern="^(test|store)$")
    api_base_url: str = Field(default="", max_length=300, pattern=r"^(https://\S+)?$")


class ShareIn(BaseModel):
    artifact_id: str = Field(max_length=32)
    emails: list[EmailStr] = Field(min_length=1, max_length=mobile.MAX_TESTERS)
    note: str = Field(default="", max_length=1000)


# ------------------------------------------------------------------------------------------- connections
@router.get("/connections/catalogue")
def catalogue(p: Principal = Depends(require("projects.view"))):
    return conn_svc.catalogue()


@router.get(P + "/connections")
def list_connections(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    get_project_for(db, p, project_id)
    return [conn_svc.public(c) for c in conn_svc.project_connections(db, project_id)]


@router.put(P + "/connections", status_code=200)
def upsert_connection(project_id: str, body: ConnectionIn, p: Principal = Depends(require("integrations.manage")),
                      db: Session = Depends(get_db)):
    """Create or update a connection. Secrets left empty keep their stored value; they are never returned."""
    proj = get_project_for(db, p, project_id)
    c = db.scalars(select(ProjectConnection).where(ProjectConnection.project_id == proj.id, ProjectConnection.kind == body.kind,
                                                   ProjectConnection.name == body.name)).first()
    try:
        cfg, sec = conn_svc.validate(body.kind, {k: str(v) for k, v in body.config.items()}, body.secrets,
                                     conn_svc.secrets_of(c) if c else None)
    except conn_svc.ConnectionError_ as e:
        raise HTTPException(422, str(e)) from e
    created = c is None
    if created:
        c = ProjectConnection(tenant_id=proj.tenant_id, project_id=proj.id, kind=body.kind, name=body.name,
                              created_by=p.user.id)
        db.add(c)
    c.config, c.status, c.last_test = cfg, "untested", {}
    conn_svc.save(db, c, sec)
    db.flush()
    audit.record(db, "connection.created" if created else "connection.updated", resource_type="project_connection",
                 resource_id=c.id, data={"kind": c.kind, "name": c.name, "secrets": sorted(sec)}, **p.audit_kwargs())
    db.commit()
    return conn_svc.public(c)


def _conn(db: Session, p: Principal, project_id: str, connection_id: str) -> ProjectConnection:
    get_project_for(db, p, project_id)
    c = db.get(ProjectConnection, connection_id)
    if not c or c.project_id != project_id:
        raise HTTPException(404, "Connection not found")
    return c


@router.post(P + "/connections/{connection_id}/test")
def test_connection(project_id: str, connection_id: str, p: Principal = Depends(require("integrations.manage")),
                    db: Session = Depends(get_db)):
    c = _conn(db, p, project_id, connection_id)
    from datetime import datetime, timezone

    res = conn_svc.run_test(c, private_targets_allowed(db, c.tenant_id))
    c.status = res["status"]
    c.last_test = {**res, "at": datetime.now(timezone.utc).isoformat()}
    audit.record(db, "connection.tested", resource_type="project_connection", resource_id=c.id,
                 data={"kind": c.kind, "ok": res["ok"]}, **p.audit_kwargs())
    db.commit()
    return conn_svc.public(c)


@router.delete(P + "/connections/{connection_id}")
def delete_connection(project_id: str, connection_id: str, p: Principal = Depends(require("integrations.manage")),
                      db: Session = Depends(get_db)):
    c = _conn(db, p, project_id, connection_id)
    audit.record(db, "connection.deleted", resource_type="project_connection", resource_id=c.id,
                 data={"kind": c.kind, "name": c.name}, **p.audit_kwargs())
    db.delete(c)
    db.commit()
    return {"deleted": True}


@router.post(P + "/connections/android-upload-key", status_code=201)
def generate_upload_key(project_id: str, p: Principal = Depends(require("integrations.manage")),
                        db: Session = Depends(get_db)):
    """For customers new to Google Play: create an Android upload key (PKCS12, RSA 4096, 30 years)."""
    proj = get_project_for(db, p, project_id)
    if db.scalars(select(ProjectConnection).where(ProjectConnection.project_id == proj.id,
                                                  ProjectConnection.kind == "android_signing")).first():
        raise HTTPException(409, "This project already has an Android upload key")
    key = conn_svc.generate_android_upload_key(proj.name)
    c = ProjectConnection(tenant_id=proj.tenant_id, project_id=proj.id, kind="android_signing", name="default",
                          config={"alias": key["alias"], "generated": "true"}, created_by=p.user.id)
    conn_svc.save(db, c, {k: key[k] for k in ("keystore_base64", "store_password", "key_password")})
    db.add(c)
    db.flush()
    c.last_test = conn_svc.run_test(c)
    c.status = c.last_test["status"]
    audit.record(db, "connection.upload_key_generated", resource_type="project_connection", resource_id=c.id,
                 **p.audit_kwargs())
    db.commit()
    return conn_svc.public(c)


@router.get(P + "/connections/{connection_id}/upload-key-backup")
def upload_key_backup(project_id: str, connection_id: str, p: Principal = Depends(require("integrations.manage")),
                      db: Session = Depends(get_db)):
    """The customer's own upload key and password, for safekeeping. Audited."""
    c = _conn(db, p, project_id, connection_id)
    if c.kind != "android_signing":
        raise HTTPException(404, "Not an Android upload key")
    sec = conn_svc.secrets_of(c)
    audit.record(db, "connection.upload_key_downloaded", resource_type="project_connection", resource_id=c.id,
                 **p.audit_kwargs())
    db.commit()
    text = (f"Android upload key\nAlias: {c.config.get('alias', 'upload')}\nKeystore password: {sec['store_password']}\n"
            f"Key password: {sec.get('key_password') or sec['store_password']}\nKeystore type: PKCS12\n\n"
            "Keep this file and upload-key.p12 somewhere safe. If they are lost, ask Google Play support to reset the "
            "upload key.\n")
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("upload-key.p12", base64.b64decode(sec["keystore_base64"]))
        z.writestr("README.txt", text)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="android-upload-key.zip"',
                             "Cache-Control": "no-store"})


# ------------------------------------------------------------------------------------------- mobile builds
def _build_out(db: Session, b: MobileBuild) -> dict:
    d = to_dict(b)
    if b.approval_id:
        from ..models import Approval

        ap = db.get(Approval, b.approval_id)
        d["approval_status"] = ap.status if ap else None
    return d


@router.get(P + "/mobile")
def mobile_overview(project_id: str, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    files = storage.read_workspace(proj.tenant_id, proj.id, max_chars=2_000_000)
    builds = db.scalars(select(MobileBuild).where(MobileBuild.project_id == proj.id)
                        .order_by(MobileBuild.created_at.desc()).limit(30)).all()
    published = None
    try:
        published = mobile._branch(db, proj).name
    except mobile.MobileError:
        pass
    return {
        "has_mobile_app": mobile.has_mobile_app(files),
        "repository_connected": bool(proj.repository_id),
        "published_branch": published,
        "app_id": mobile.app_id_for(proj, {c.kind: c for c in conn_svc.project_connections(db, proj.id)}),
        "store_ready": {pl: mobile.store_readiness(db, proj, pl) for pl in ("android", "ios")},
        "builds": [_build_out(db, b) for b in builds],
    }


@router.post(P + "/mobile/publish", status_code=202)
def publish_to_github(project_id: str, p: Principal = Depends(require("projects.edit")), db: Session = Depends(get_db)):
    """Publish the latest release to the connected repository (asf/* branch and pull request), e.g. after the
    repository was connected late. The default branch is never written."""
    proj = get_project_for(db, p, project_id)
    if not proj.repository_id:
        raise HTTPException(409, "Connect a GitHub repository to this project first")
    rec = db.scalars(select(ReleaseRecord).where(ReleaseRecord.project_id == proj.id)
                     .order_by(ReleaseRecord.created_at.desc())).first()
    if not rec:
        raise HTTPException(409, "No release package exists yet")
    running = db.scalars(select(BackgroundJob).where(BackgroundJob.project_id == proj.id, BackgroundJob.kind == "publish",
                                                     BackgroundJob.status.in_(("queued", "running")))).first()
    if running:
        return to_dict(running)
    job = BackgroundJob(tenant_id=proj.tenant_id, project_id=proj.id, kind="publish", payload={"release_id": rec.id},
                        max_attempts=3)
    db.add(job)
    audit.record(db, "git.publish_requested", resource_type="project", resource_id=proj.id, **p.audit_kwargs())
    db.commit()
    return to_dict(job)


@router.post(P + "/mobile/builds", status_code=201)
def start_build(project_id: str, body: BuildIn, p: Principal = Depends(require("workflow.run")), db: Session = Depends(get_db)):
    proj = get_project_for(db, p, project_id)
    if body.purpose == "store" and not p.can("deploy.execute"):
        raise HTTPException(403, "Store releases need deployment permission")
    try:
        b = mobile.request_build(db, proj, body.platform, body.purpose, p.user.id, body.api_base_url)
    except mobile.MobileError as e:
        raise HTTPException(409, str(e)) from e
    db.commit()
    return _build_out(db, b)


def _build(db: Session, p: Principal, project_id: str, build_id: str) -> MobileBuild:
    get_project_for(db, p, project_id)
    b = db.get(MobileBuild, build_id)
    if not b or b.project_id != project_id:
        raise HTTPException(404, "Build not found")
    return b


@router.post(P + "/mobile/builds/{build_id}/share")
def share_build(project_id: str, build_id: str, body: ShareIn, p: Principal = Depends(require("workflow.run")),
                db: Session = Depends(get_db)):
    b = _build(db, p, project_id, build_id)
    proj = get_project_for(db, p, project_id)
    try:
        res = mobile.share(db, proj, b, body.artifact_id, [str(e) for e in body.emails], body.note, p.user.email)
    except mobile.MobileError as e:
        raise HTTPException(409, str(e)) from e
    audit.record(db, "mobile.build_shared", resource_type="mobile_build", resource_id=b.id,
                 data={"sent": len(res["sent"]), "failed": len(res["failed"])}, **p.audit_kwargs())
    db.commit()
    if not res["sent"]:
        raise HTTPException(502, "Email could not be sent. Check the platform's mail settings.")
    return res


@router.post(P + "/mobile/builds/{build_id}/link")
def build_link(project_id: str, build_id: str, artifact_id: str, p: Principal = Depends(require("workflow.run")),
               db: Session = Depends(get_db)):
    """A 7-day download link to give testers directly (for example in a chat)."""
    b = _build(db, p, project_id, build_id)
    if not any(a["artifact_id"] == artifact_id for a in b.artifacts):
        raise HTTPException(404, "That file is not part of this build")
    from ..config import get_settings

    audit.record(db, "mobile.link_created", resource_type="mobile_build", resource_id=b.id, **p.audit_kwargs())
    db.commit()
    return {"url": f"{get_settings().public_url.rstrip('/')}/api/v1/public/mobile-downloads/{mobile.download_token(artifact_id)}",
            "expires_in_days": 7}


@router.get("/public/mobile-downloads/{token}", include_in_schema=False)
def public_download(token: str, db: Session = Depends(get_db)):
    try:
        artifact_id = mobile.artifact_from_token(token)
    except PyJWTError as e:
        raise HTTPException(404, "This download link is invalid or has expired") from e
    a = db.get(Artifact, artifact_id)
    if not a or a.kind != "mobile_build" or not storage.artifact_path_ok(a):
        raise HTTPException(404, "This download link is invalid or has expired")
    return FileResponse(a.path, media_type=a.mime, filename=a.name, headers={"Cache-Control": "private, no-store"})

