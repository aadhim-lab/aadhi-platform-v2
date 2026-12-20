"""Tenant-scoped artifact storage on a local / mounted volume (S3-compatible backends can replace it)."""
from __future__ import annotations

import hashlib
import io
import mimetypes
import os
import zipfile
from pathlib import Path, PurePosixPath

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Artifact


def project_root(tenant_id: str, project_id: str) -> Path:
    root = Path(get_settings().artifact_dir) / tenant_id / project_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def workspace(tenant_id: str, project_id: str) -> Path:
    p = project_root(tenant_id, project_id) / "workspace"
    p.mkdir(parents=True, exist_ok=True)
    return p


def safe_rel_path(path: str) -> str:
    """Normalise a generated file path and refuse anything that escapes the workspace."""
    p = PurePosixPath(path.replace("\\", "/").lstrip("/"))
    if not str(p) or any(part in ("..", "") for part in p.parts) or str(p).startswith(".git/") or p.parts[0] == ".git":
        raise ValueError(f"Unsafe path: {path}")
    if len(str(p)) > 300:
        raise ValueError("Path too long")
    return str(p)


def write_workspace_file(tenant_id: str, project_id: str, rel: str, content: str) -> Path:
    rel = safe_rel_path(rel)
    dest = workspace(tenant_id, project_id) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    return dest


def read_workspace(tenant_id: str, project_id: str, max_chars: int = 400_000) -> dict[str, str]:
    ws = workspace(tenant_id, project_id)
    out: dict[str, str] = {}
    total = 0
    for f in sorted(ws.rglob("*")):
        if f.is_file():
            rel = f.relative_to(ws).as_posix()
            try:
                txt = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            total += len(txt)
            if total > max_chars:
                out[rel] = "[truncated: workspace exceeds review window]"
                break
            out[rel] = txt
    return out


def store_bytes(db: Session, tenant_id: str, project_id: str, kind: str, name: str, data: bytes,
                task_id: str | None = None, mime: str | None = None, meta: dict | None = None) -> Artifact:
    root = project_root(tenant_id, project_id) / "artifacts"
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[-120:] or "artifact"
    path = root / f"{digest[:16]}_{safe_name}"
    path.write_bytes(data)
    art = Artifact(
        tenant_id=tenant_id, project_id=project_id, task_id=task_id, kind=kind, name=name,
        path=str(path), mime=mime or mimetypes.guess_type(name)[0] or "application/octet-stream",
        size=len(data), sha256=digest, meta=meta or {},
    )
    db.add(art)
    db.flush()
    return art


def zip_workspace(tenant_id: str, project_id: str, extra: dict[str, str] | None = None) -> bytes:
    ws = workspace(tenant_id, project_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(ws.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(ws).as_posix())
        for name, content in (extra or {}).items():
            z.writestr(name, content)
    return buf.getvalue()


def artifact_path_ok(art: Artifact) -> bool:
    base = os.path.realpath(get_settings().artifact_dir)
    return os.path.realpath(art.path).startswith(base + os.sep) and os.path.isfile(art.path)
