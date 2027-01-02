"""Tenant-scoped storage for project workspaces and artifacts.

Two backends, chosen with ASF_STORAGE_BACKEND:
- ``local`` (default): a local or mounted volume at ASF_ARTIFACT_DIR. The api and worker must share it.
- ``s3``: any S3-compatible object store (AWS S3, Cloudflare R2, MinIO, Backblaze, Wasabi...). Nothing is kept on the
  container's disk, so the api and the worker can run on different servers and move freely.

Keys are ``{tenant}/{project}/workspace/{path}`` and ``{tenant}/{project}/artifacts/{sha16}_{name}``. Artifact.path holds
the key; rows written before keys were introduced hold an absolute local path, which is still understood.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import mimetypes
import os
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Iterator

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Artifact


# ------------------------------------------------------------------------------------------------- backends
class LocalBackend:
    def __init__(self, root: str):
        self.root = Path(root)

    def _p(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not str(p).startswith(str(self.root.resolve()) + os.sep):
            raise ValueError("Key escapes the storage root")
        return p

    def put(self, key: str, data: bytes, mime: str = "") -> None:
        p = self._p(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)  # atomic, so readers never see half a file

    def get(self, key: str) -> bytes | None:
        p = self._p(key)
        return p.read_bytes() if p.is_file() else None

    def list(self, prefix: str) -> list[tuple[str, int]]:
        base = self._p(prefix.rstrip("/")) if prefix.strip("/") else self.root
        if not base.is_dir():
            return []
        root = self.root.resolve()
        return sorted((f.resolve().relative_to(root).as_posix(), f.stat().st_size)
                      for f in base.rglob("*") if f.is_file() and not f.name.endswith(".tmp"))

    def exists(self, key: str) -> bool:
        return self._p(key).is_file()

    def delete(self, key: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            self._p(key).unlink()

    def local_path(self, key: str) -> str | None:
        p = self._p(key)
        return str(p) if p.is_file() else None


class S3Backend:
    def __init__(self, bucket: str, prefix: str = "", **client_kw):
        import boto3
        from botocore.config import Config

        self.bucket, self.prefix = bucket, prefix.strip("/") + "/" if prefix.strip("/") else ""
        self.s3 = boto3.client("s3", config=Config(retries={"max_attempts": 5, "mode": "standard"},
                                                   signature_version="s3v4"), **client_kw)

    def _k(self, key: str) -> str:
        return self.prefix + key

    def put(self, key: str, data: bytes, mime: str = "") -> None:
        extra = {"ContentType": mime} if mime else {}
        if get_settings().s3_server_side_encryption:
            extra["ServerSideEncryption"] = "AES256"
        self.s3.put_object(Bucket=self.bucket, Key=self._k(key), Body=data, **extra)

    def get(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=self._k(key))["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None

    def list(self, prefix: str) -> list[tuple[str, int]]:
        out = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self._k(prefix)):
            for o in page.get("Contents", []):
                out.append((o["Key"][len(self.prefix):], o["Size"]))
        return sorted(out)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._k(key))
            return True
        except ClientError:
            return False

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=self._k(key))

    def local_path(self, key: str) -> str | None:
        return None


@lru_cache
def backend() -> LocalBackend | S3Backend:
    s = get_settings()
    if s.storage_backend == "s3":
        kw = {k: v for k, v in {"endpoint_url": s.s3_endpoint_url or None, "region_name": s.s3_region or None,
                                "aws_access_key_id": s.s3_access_key_id or None,
                                "aws_secret_access_key": s.s3_secret_access_key or None}.items() if v}
        return S3Backend(s.s3_bucket, s.s3_prefix, **kw)
    return LocalBackend(s.artifact_dir)


def reset_backend() -> None:
    backend.cache_clear()


# ------------------------------------------------------------------------------------------------- keys
def _project_prefix(tenant_id: str, project_id: str) -> str:
    return f"{tenant_id}/{project_id}"


def _ws_prefix(tenant_id: str, project_id: str) -> str:
    return f"{_project_prefix(tenant_id, project_id)}/workspace/"


def safe_rel_path(path: str) -> str:
    """Normalise a generated file path and refuse anything that escapes the workspace."""
    p = PurePosixPath(path.replace("\\", "/").lstrip("/"))
    if not str(p) or any(part in ("..", "") for part in p.parts) or str(p).startswith(".git/") or p.parts[0] == ".git":
        raise ValueError(f"Unsafe path: {path}")
    if len(str(p)) > 300:
        raise ValueError("Path too long")
    return str(p)


def artifact_key(art: Artifact) -> str:
    """Artifact.path is a storage key; older rows hold an absolute path under the local artifact directory."""
    path = art.path
    if os.path.isabs(path):
        base = os.path.realpath(get_settings().artifact_dir)
        real = os.path.realpath(path)
        if not real.startswith(base + os.sep):
            raise ValueError("Artifact path is outside the artifact directory")
        return os.path.relpath(real, base).replace(os.sep, "/")
    return path


# ------------------------------------------------------------------------------------------------- workspace
def write_workspace_file(tenant_id: str, project_id: str, rel: str, content: str) -> str:
    rel = safe_rel_path(rel)
    backend().put(_ws_prefix(tenant_id, project_id) + rel, content.encode("utf-8"), "text/plain; charset=utf-8")
    return rel


def delete_workspace_file(tenant_id: str, project_id: str, rel: str) -> str:
    rel = safe_rel_path(rel)
    backend().delete(_ws_prefix(tenant_id, project_id) + rel)
    return rel


def workspace_files(tenant_id: str, project_id: str) -> list[tuple[str, int]]:
    pre = _ws_prefix(tenant_id, project_id)
    return [(k[len(pre):], size) for k, size in backend().list(pre)]


def read_workspace_file(tenant_id: str, project_id: str, rel: str) -> bytes | None:
    return backend().get(_ws_prefix(tenant_id, project_id) + safe_rel_path(rel))


def read_workspace(tenant_id: str, project_id: str, max_chars: int = 400_000) -> dict[str, str]:
    out: dict[str, str] = {}
    total = 0
    b, pre = backend(), _ws_prefix(tenant_id, project_id)
    for rel, _size in workspace_files(tenant_id, project_id):
        data = b.get(pre + rel)
        if data is None:
            continue
        try:
            txt = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        total += len(txt)
        if total > max_chars:
            out[rel] = "[truncated: workspace exceeds review window]"
            break
        out[rel] = txt
    return out


@contextlib.contextmanager
def materialized_workspace(tenant_id: str, project_id: str) -> Iterator[Path]:
    """A private local copy of the workspace (for tools that need real files), removed afterwards."""
    b, pre = backend(), _ws_prefix(tenant_id, project_id)
    with tempfile.TemporaryDirectory(prefix="asf-ws-") as tmp:
        root = Path(tmp)
        for rel, _size in workspace_files(tenant_id, project_id):
            data = b.get(pre + rel)
            if data is not None:
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
        yield root


def zip_workspace(tenant_id: str, project_id: str, extra: dict[str, str] | None = None) -> bytes:
    b, pre = backend(), _ws_prefix(tenant_id, project_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, _size in workspace_files(tenant_id, project_id):
            data = b.get(pre + rel)
            if data is not None:
                z.writestr(rel, data)
        for name, content in (extra or {}).items():
            z.writestr(name, content)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------- artifacts
def store_bytes(db: Session, tenant_id: str, project_id: str, kind: str, name: str, data: bytes,
                task_id: str | None = None, mime: str | None = None, meta: dict | None = None) -> Artifact:
    digest = hashlib.sha256(data).hexdigest()
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[-120:] or "artifact"
    key = f"{_project_prefix(tenant_id, project_id)}/artifacts/{digest[:16]}_{safe_name}"
    mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
    backend().put(key, data, mime)
    art = Artifact(tenant_id=tenant_id, project_id=project_id, task_id=task_id, kind=kind, name=name, path=key,
                   mime=mime, size=len(data), sha256=digest, meta=meta or {})
    db.add(art)
    db.flush()
    return art


def artifact_path_ok(art: Artifact) -> bool:
    """True when the artifact's bytes exist in storage."""
    try:
        key = artifact_key(art)
    except ValueError:
        return False
    return backend().exists(key)


def read_artifact(art: Artifact) -> bytes | None:
    return backend().get(artifact_key(art))


def artifact_response(art: Artifact, inline: bool = False, cache: str = "private, max-age=300"):
    """HTTP response for an artifact: a file response on local storage, the object's bytes on S3."""
    from fastapi.responses import FileResponse, Response

    key = artifact_key(art)
    disposition = "inline" if inline else "attachment"
    local = backend().local_path(key)
    if local:
        return FileResponse(local, media_type=art.mime, filename=art.name, content_disposition_type=disposition,
                            headers={"Cache-Control": cache})
    data = backend().get(key)
    if data is None:
        from fastapi import HTTPException

        raise HTTPException(404, "Artifact not found")
    from urllib.parse import quote

    return Response(data, media_type=art.mime, headers={
        "Cache-Control": cache,
        "Content-Disposition": f"{disposition}; filename*=utf-8''{quote(art.name)}"})
