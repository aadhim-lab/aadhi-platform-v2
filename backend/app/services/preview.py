"""App previews: run the generated app at a temporary link before anything is pushed to GitHub.

The platform plans how to run the app (:mod:`.preview_plan`), packs the workspace with the preview scripts and
sends it to the preview runner, which builds and runs it in capped containers sealed off from the internet and
from the platform. The link is ``<preview_public_url>/__open/<key>``; it stops working when the preview expires
(24 hours) or is stopped. One preview per project: starting a new one replaces the old one.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import secrets
import tarfile
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..models import AppPreview, BackgroundJob, Project
from . import storage
from .mobile import Reschedule
from .preview_plan import make_plan

ACTIVE = ("queued", "building", "starting", "running")
TEXT_LIMIT = 2_000_000  # characters of source read for planning


class PreviewError(RuntimeError):
    pass


_health = {"at": 0.0, "ok": False}


def enabled() -> bool:
    """Previews are offered when a preview runner is configured and answers (checked at most once a minute)."""
    s = get_settings()
    if not s.preview_runner_url:
        return False
    if time.monotonic() - _health["at"] > 60:
        try:
            r = httpx.get(f"{s.preview_runner_url.rstrip('/')}/v1/health", timeout=3)
            _health["ok"] = r.status_code == 200
        except httpx.HTTPError:
            _health["ok"] = False
        _health["at"] = time.monotonic()
    return _health["ok"]


def signature(key: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), f"asf-preview:{key}".encode(), hashlib.sha256).hexdigest()


def verify(db: Session, key: str, sig: str) -> bool:
    """The runner asks this before acting on a request: genuine only for a live preview this platform signed."""
    if not hmac.compare_digest(signature(key), sig):
        return False
    p = db.scalars(select(AppPreview).where(AppPreview.key == key)).first()
    return p is not None and p.status in ACTIVE


def link(p: AppPreview) -> str:
    return f"{get_settings().preview_public_url.rstrip('/')}/__open/{p.key}"


def public(p: AppPreview) -> dict:
    return {
        "id": p.id, "status": p.status, "step": p.step, "error": p.error,
        "url": link(p) if p.status == "running" else "",
        "expires_at": p.expires_at.isoformat() if p.expires_at else None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "plan": p.plan, "build_log": p.build_log[-20000:], "app_log": p.app_log[-20000:],
    }


def latest(db: Session, project_id: str) -> AppPreview | None:
    """The newest preview a person asked for (QA's run checks are not shown as the project's preview)."""
    for p in db.scalars(select(AppPreview).where(AppPreview.project_id == project_id)
                        .order_by(AppPreview.created_at.desc()).limit(20)):
        if (p.plan or {}).get("purpose") != "run_check":
            return p
    return None


def _client(key: str) -> httpx.Client:
    s = get_settings()
    auth = f"Bearer {s.preview_runner_token}" if s.preview_runner_token else f"Signature {signature(key)}"
    return httpx.Client(base_url=s.preview_runner_url.rstrip("/"), timeout=60, headers={"Authorization": auth})


def _bundle(project: Project, plan) -> bytes:
    """tar.gz of the workspace plus the preview scripts, owned by the preview's unprivileged user (uid 1000)."""
    b, pre = storage.backend(), storage._ws_prefix(project.tenant_id, project.id)
    buf = io.BytesIO()
    limit = get_settings().preview_max_bundle_mb * 1024 * 1024
    total = 0

    dirs: set[str] = set()

    def add_dirs(tf: tarfile.TarFile, rel: str) -> None:
        # Explicit folder entries, so every folder belongs to the preview user (not root) inside the container.
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if d not in dirs:
                dirs.add(d)
                info = tarfile.TarInfo(d)
                info.type, info.mode, info.uid, info.gid, info.uname, info.gname = tarfile.DIRTYPE, 0o755, 1000, 1000, "node", "node"
                tf.addfile(info)

    def add(tf: tarfile.TarFile, rel: str, data: bytes, mode: int = 0o644) -> None:
        nonlocal total
        add_dirs(tf, rel)
        total += len(data)
        if total > limit:
            raise PreviewError(f"The project's files are larger than {limit // (1024 * 1024)} MB, too big to preview.")
        info = tarfile.TarInfo(rel)
        info.size, info.mode, info.uid, info.gid, info.uname, info.gname = len(data), mode, 1000, 1000, "node", "node"
        info.mtime = int(datetime.now(timezone.utc).timestamp())
        tf.addfile(info, io.BytesIO(data))

    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        overrides = {**plan.rewrites, **plan.generated}
        for rel, _size in storage.workspace_files(project.tenant_id, project.id):
            if rel in overrides or rel.startswith(".asf-preview/") or rel.split("/")[0] in ("node_modules", ".git"):
                continue
            data = b.get(pre + rel)
            if data is not None:
                add(tf, rel, data)
        for rel, content in overrides.items():
            add(tf, rel, content.encode(), 0o755 if rel.endswith(".sh") else 0o644)
    return buf.getvalue()


def start(db: Session, project: Project, user_id: str) -> AppPreview:
    if not enabled():
        raise PreviewError("Previews are not set up on this server yet.")
    files = storage.read_workspace(project.tenant_id, project.id, max_chars=TEXT_LIMIT)
    if not files:
        raise PreviewError("This project has no files yet. Run the build first.")
    plan = make_plan(files, get_settings().preview_public_url.rstrip("/"))
    if plan.problem:
        raise PreviewError(plan.problem)
    for old in db.scalars(select(AppPreview).where(AppPreview.project_id == project.id,
                                                   AppPreview.status.in_(ACTIVE))):
        old.status, old.step = "stopped", "Replaced by a newer preview"
    p = AppPreview(tenant_id=project.tenant_id, project_id=project.id, key=secrets.token_hex(16), status="queued",
                   step="Waiting to start", plan=plan.summary(), requested_by=user_id,
                   expires_at=datetime.now(timezone.utc) + timedelta(hours=24))
    db.add(p)
    db.flush()
    db.add(BackgroundJob(tenant_id=project.tenant_id, project_id=project.id, kind="preview_start",
                         payload={"preview_id": p.id}, max_attempts=3))
    audit.record(db, "preview.requested", tenant_id=project.tenant_id, actor_id=user_id, resource_type="app_preview",
                 resource_id=p.id, data={"plan": plan.summary()})
    return p


def stop(db: Session, p: AppPreview) -> None:
    if p.status in ACTIVE and enabled():
        try:
            with _client(p.key) as c:
                c.delete(f"/v1/previews/{p.key}")
        except httpx.HTTPError:
            pass  # the runner also removes it when it expires
    p.status, p.step = "stopped", "Stopped"


def _apply(p: AppPreview, data: dict) -> None:
    p.status = data.get("status", p.status) if p.status != "stopped" else p.status
    p.step = (data.get("step") or p.step)[:200]
    p.error = data.get("error") or ""
    p.build_log = data.get("build_log") or p.build_log
    p.app_log = data.get("app_log") or p.app_log


def start_job(db: Session, job: BackgroundJob) -> dict:
    p = db.get(AppPreview, job.payload["preview_id"])
    if p is None or p.status != "queued":
        return {"skipped": True}
    project = db.get(Project, p.project_id)
    files = storage.read_workspace(project.tenant_id, project.id, max_chars=TEXT_LIMIT)
    plan = make_plan(files, get_settings().preview_public_url.rstrip("/"))
    if plan.problem:
        p.status, p.error = "failed", plan.problem
        return {"failed": plan.problem}
    try:
        bundle = _bundle(project, plan)
    except PreviewError as e:
        p.status, p.error = "failed", str(e)
        return {"failed": str(e)}
    with _client(p.key) as c:
        r = c.post("/v1/previews", data={"key": p.key, "project": project.id, "plan": json.dumps(plan.runner_plan())},
                   files={"bundle": ("app.tar.gz", bundle, "application/gzip")})
    if r.status_code == 429:
        p.step = "Waiting for a free preview slot"
        raise Reschedule(60)
    if r.status_code >= 400:
        p.status, p.error = "failed", f"The preview service refused the app ({r.status_code}): {r.text[:300]}"
        return {"failed": p.error}
    _apply(p, r.json())
    db.add(BackgroundJob(tenant_id=p.tenant_id, project_id=p.project_id, kind="preview_watch",
                         payload={"preview_id": p.id}, max_attempts=5))
    return {"sent": len(bundle)}


def watch_job(db: Session, job: BackgroundJob) -> dict:
    p = db.get(AppPreview, job.payload["preview_id"])
    if p is None or p.status in ("failed", "stopped"):
        return {"done": True}
    with _client(p.key) as c:
        r = c.get(f"/v1/previews/{p.key}")
    if r.status_code == 404:
        p.status, p.step = "stopped", "No longer running"
        return {"done": True}
    r.raise_for_status()
    _apply(p, r.json())
    if p.status == "running":
        if not job.payload.get("notified"):
            audit.notify(db, p.tenant_id, "Preview ready", "The app preview is running for 24 hours.",
                         link=f"/projects/{p.project_id}", kind="success")
            job.payload = {**job.payload, "notified": True}
        if p.expires_at and p.expires_at < datetime.now(timezone.utc):
            stop(db, p)
            return {"expired": True}
        raise Reschedule(600)  # keep the status fresh until it expires
    if p.status in ("failed", "stopped"):
        return {"status": p.status}
    raise Reschedule(8)


def gave_up(db: Session, job: BackgroundJob) -> None:
    p = db.get(AppPreview, (job.payload or {}).get("preview_id", ""))
    if p is not None and p.status in ("queued", "building", "starting"):
        p.status = "failed"
        p.error = p.error or f"The preview service could not be reached: {job.error}"[:500]
