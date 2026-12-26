from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import many, to_dict
from ..db import get_db
from ..deps import Principal, require
from ..models import CloudConnection, ModelProvider, Repository, RepositoryConnection, Tenant
from ..netguard import UnsafeTarget, check_url, private_targets_allowed
from ..security import decrypt_secret, encrypt_secret, mask
from ..services.github import GitHub, GitHubError
from ..services.model_gateway import (
    DEFAULT_MODELS,
    ModelError,
    ProviderConfig,
    local_status,
    test_provider,
)

router = APIRouter(tags=["integrations"])


class GitHubConnectIn(BaseModel):
    token: str = Field(min_length=20, max_length=500)


class RepoImportIn(BaseModel):
    full_names: list[str] = Field(min_length=1, max_length=50)


class ModelProviderIn(BaseModel):
    provider: str = Field(pattern="^(anthropic|openai|ollama|openai_compatible)$")
    model: str = Field(default="", max_length=120)
    base_url: str = Field(default="", max_length=500)
    api_key: str = Field(default="", max_length=500)


class CloudConnectionIn(BaseModel):
    provider: str = Field(pattern="^(aws|azure|gcp|oci|hostinger|vps|cloudflare)$")
    name: str = Field(min_length=2, max_length=200)
    account_ref: str = Field(default="", max_length=300)
    regions: list[str] = Field(default_factory=list)
    credentials: str = Field(default="", max_length=10000)
    scopes: list[str] = Field(default_factory=list)


# ------------------------------------------------------------------------------------------ GitHub
@router.get("/integrations/github")
def github_status(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    conns = db.scalars(select(RepositoryConnection).where(RepositoryConnection.tenant_id == p.tenant_id)).all()
    repos = db.scalars(select(Repository).where(Repository.tenant_id == p.tenant_id).order_by(Repository.full_name)).all()
    return {"connections": many(conns), "repositories": many(repos, exclude={"discovery"})}


@router.post("/integrations/github", status_code=201)
def github_connect(body: GitHubConnectIn, p: Principal = Depends(require("integrations.manage")),
                   db: Session = Depends(get_db)):
    gh = GitHub(body.token.strip())
    try:
        me = gh.whoami()
    except GitHubError as e:
        raise HTTPException(400, f"GitHub rejected the token: {e}") from e
    conn = RepositoryConnection(tenant_id=p.tenant_id, provider="github", account_login=me.get("login", ""),
                                token_enc=encrypt_secret(body.token.strip()), scopes=[], status="active",
                                created_by=p.user.id)
    db.add(conn)
    audit.record(db, "integration.github_connected", resource_type="repository_connection", data={"login": me.get("login")},
                 **p.audit_kwargs())
    db.commit()
    return to_dict(conn)


@router.delete("/integrations/github/{connection_id}")
def github_disconnect(connection_id: str, p: Principal = Depends(require("integrations.manage")), db: Session = Depends(get_db)):
    conn = db.get(RepositoryConnection, connection_id)
    if not conn or conn.tenant_id != p.tenant_id:
        raise HTTPException(404, "Connection not found")
    conn.status = "revoked"
    conn.token_enc = encrypt_secret("revoked")
    audit.record(db, "integration.github_revoked", resource_type="repository_connection", resource_id=conn.id, **p.audit_kwargs())
    db.commit()
    return {"ok": True}


@router.get("/integrations/github/{connection_id}/available")
def github_available(connection_id: str, page: int = 1, p: Principal = Depends(require("integrations.manage")),
                     db: Session = Depends(get_db)):
    conn = db.get(RepositoryConnection, connection_id)
    if not conn or conn.tenant_id != p.tenant_id or conn.status != "active":
        raise HTTPException(404, "Connection not found")
    try:
        repos = GitHub(decrypt_secret(conn.token_enc)).list_repos(page=max(1, page))
    except GitHubError as e:
        raise HTTPException(502, str(e)) from e
    return [{"full_name": r["full_name"], "private": r["private"], "default_branch": r["default_branch"],
             "permissions": r.get("permissions", {}), "pushed_at": r.get("pushed_at")} for r in repos]


@router.post("/integrations/github/{connection_id}/import")
def github_import(connection_id: str, body: RepoImportIn, p: Principal = Depends(require("integrations.manage")),
                  db: Session = Depends(get_db)):
    conn = db.get(RepositoryConnection, connection_id)
    if not conn or conn.tenant_id != p.tenant_id or conn.status != "active":
        raise HTTPException(404, "Connection not found")
    gh = GitHub(decrypt_secret(conn.token_enc))
    out = []
    for name in body.full_names:
        try:
            r = gh.repo(name)
        except GitHubError as e:
            raise HTTPException(400, f"{name}: {e}") from e
        repo = db.scalars(select(Repository).where(Repository.tenant_id == p.tenant_id, Repository.full_name == r["full_name"])).first()
        if not repo:
            repo = Repository(tenant_id=p.tenant_id, connection_id=conn.id, full_name=r["full_name"])
            db.add(repo)
        repo.connection_id, repo.default_branch, repo.private = conn.id, r["default_branch"], r["private"]
        repo.url, repo.permissions = r["html_url"], r.get("permissions", {})
        out.append(repo)
    audit.record(db, "integration.repositories_imported", data={"repos": body.full_names}, **p.audit_kwargs())
    db.commit()
    return many(out, exclude={"discovery"})


# ------------------------------------------------------------------------------------------ Models (BYOK)
@router.get("/integrations/models")
def models(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    from ..config import get_settings

    s = get_settings()
    rows = db.scalars(select(ModelProvider).where(ModelProvider.tenant_id == p.tenant_id)).all()
    tenant = db.get(Tenant, p.tenant_id)
    platform_ok = s.model_provider != "none" and not (tenant and tenant.plan == "trial")
    return {
        "tenant": [to_dict(m, extra={"api_key": mask(decrypt_secret(m.api_key_enc)) if m.api_key_enc else ""}) for m in rows],
        "platform_default": {"provider": s.model_provider, "model": s.model_name or DEFAULT_MODELS.get(s.model_provider, "")}
        if platform_ok else None,
        "byok_required": bool(tenant and tenant.plan == "trial") and not s.local_models_enabled,
        "local": local_status(),
    }


@router.post("/integrations/models", status_code=201)
def set_model(body: ModelProviderIn, p: Principal = Depends(require("agents.manage")), db: Session = Depends(get_db)):
    if body.provider in ("anthropic", "openai") and not body.api_key:
        existing = db.scalars(select(ModelProvider).where(ModelProvider.tenant_id == p.tenant_id,
                                                          ModelProvider.provider == body.provider)).first()
        if not existing or not existing.api_key_enc:
            raise HTTPException(422, "An API key is required for this provider")
    if body.provider in ("ollama", "openai_compatible") and not body.base_url:
        raise HTTPException(422, "A base URL is required for this provider")
    if body.base_url:
        try:
            check_url(body.base_url, private_targets_allowed(db, p.tenant_id))
        except UnsafeTarget as e:
            raise HTTPException(422, f"Model endpoint not allowed: {e}") from e
    for m in db.scalars(select(ModelProvider).where(ModelProvider.tenant_id == p.tenant_id)):
        m.is_default = False
    mp = db.scalars(select(ModelProvider).where(ModelProvider.tenant_id == p.tenant_id,
                                                ModelProvider.provider == body.provider)).first()
    if not mp:
        mp = ModelProvider(tenant_id=p.tenant_id, provider=body.provider, model="")
        db.add(mp)
    mp.model = body.model or DEFAULT_MODELS.get(body.provider, "")
    mp.base_url = body.base_url
    if body.api_key:
        mp.api_key_enc = encrypt_secret(body.api_key)
    mp.is_default, mp.status = True, "unverified"
    audit.record(db, "integration.model_configured", data={"provider": body.provider, "model": mp.model}, **p.audit_kwargs())
    db.commit()
    return to_dict(mp)


@router.post("/integrations/models/{provider_id}/test")
def test_model(provider_id: str, p: Principal = Depends(require("agents.manage")), db: Session = Depends(get_db)):
    mp = db.get(ModelProvider, provider_id)
    if not mp or mp.tenant_id != p.tenant_id:
        raise HTTPException(404, "Provider not found")
    cfg = ProviderConfig(mp.provider, mp.model, decrypt_secret(mp.api_key_enc), mp.base_url, "tenant")
    try:
        if mp.base_url:
            check_url(mp.base_url, private_targets_allowed(db, p.tenant_id))
        out = test_provider(cfg)
        mp.status = "verified"
        result = {"ok": True, "model": out.model, "latency_ms": out.latency_ms}
    except (ModelError, UnsafeTarget) as e:
        mp.status = "failed"
        result = {"ok": False, "error": str(e)}
    mp.last_checked_at = datetime.now(timezone.utc)
    db.commit()
    return result


@router.delete("/integrations/models/{provider_id}")
def delete_model(provider_id: str, p: Principal = Depends(require("agents.manage")), db: Session = Depends(get_db)):
    mp = db.get(ModelProvider, provider_id)
    if not mp or mp.tenant_id != p.tenant_id:
        raise HTTPException(404, "Provider not found")
    db.delete(mp)
    audit.record(db, "integration.model_removed", data={"provider": mp.provider}, **p.audit_kwargs())
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------------------------------ Cloud
CERTIFICATION = {
    "hostinger": "Reference deployment (Docker Manager) — adapter in progress",
    "vps": "Manual / runbook-driven deployment with automated health verification",
    "aws": "Not certified — connection records only",
    "azure": "Not certified — connection records only",
    "gcp": "Not certified — connection records only",
    "oci": "Not certified — connection records only",
    "cloudflare": "Not certified — connection records only",
}


@router.get("/integrations/cloud")
def cloud(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    rows = db.scalars(select(CloudConnection).where(CloudConnection.tenant_id == p.tenant_id)).all()
    return {"connections": many(rows), "providers": [{"provider": k, "support": v} for k, v in CERTIFICATION.items()]}


@router.post("/integrations/cloud", status_code=201)
def add_cloud(body: CloudConnectionIn, p: Principal = Depends(require("integrations.manage")), db: Session = Depends(get_db)):
    c = CloudConnection(tenant_id=p.tenant_id, provider=body.provider, name=body.name, account_ref=body.account_ref,
                        regions=body.regions, scopes=body.scopes,
                        credentials_enc=encrypt_secret(body.credentials) if body.credentials else None, status="unverified")
    db.add(c)
    audit.record(db, "integration.cloud_connected", data={"provider": body.provider, "name": body.name}, **p.audit_kwargs())
    db.commit()
    return to_dict(c)


@router.delete("/integrations/cloud/{connection_id}")
def delete_cloud(connection_id: str, p: Principal = Depends(require("integrations.manage")), db: Session = Depends(get_db)):
    c = db.get(CloudConnection, connection_id)
    if not c or c.tenant_id != p.tenant_id:
        raise HTTPException(404, "Connection not found")
    db.delete(c)
    audit.record(db, "integration.cloud_removed", resource_id=connection_id, **p.audit_kwargs())
    db.commit()
    return {"ok": True}
