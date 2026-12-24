from __future__ import annotations

import secrets
import string
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import many, to_dict
from ..config import get_settings
from ..db import get_db
from ..deps import Principal, require
from ..models import (
    Agent,
    AgentCapability,
    AgentVersion,
    AuditEvent,
    Policy,
    Project,
    Tenant,
    UsageRecord,
    User,
)
from ..rbac import ROLES, is_platform_role, role_rank
from ..security import hash_password
from ..seed import ensure_policies, slugify

router = APIRouter(prefix="/admin", tags=["administration"])


class UserIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    role: str = "developer"


class UserPatch(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    name: str | None = None


class TenantIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    owner_email: EmailStr
    owner_name: str = Field(min_length=1, max_length=200)
    plan: str = "enterprise"


class TenantPatch(BaseModel):
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    max_concurrent_tasks: int | None = Field(default=None, ge=1, le=64)
    status: str | None = None


class PolicyIn(BaseModel):
    value: dict


def _temp_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(14)) + "!7a"
        if any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def _check_role_assignable(p: Principal, role: str) -> None:
    if role not in ROLES:
        raise HTTPException(422, "Unknown role")
    if is_platform_role(role) and not p.can("platform.manage"):
        raise HTTPException(403, "Only platform administrators can assign platform roles")
    if role_rank(role) > role_rank(p.role):
        raise HTTPException(403, "You cannot assign a role above your own")


@router.get("/roles")
def roles(p: Principal = Depends(require("projects.view"))):
    return [{"key": k, "name": v["name"], "scope": v["scope"], "permissions": v["perms"]} for k, v in ROLES.items()]


@router.get("/users")
def users(p: Principal = Depends(require("users.manage")), db: Session = Depends(get_db)):
    return many(db.scalars(select(User).where(User.tenant_id == p.tenant_id).order_by(User.created_at)))


@router.post("/users", status_code=201)
def create_user(body: UserIn, p: Principal = Depends(require("users.manage")), db: Session = Depends(get_db)):
    _check_role_assignable(p, body.role)
    if db.scalars(select(User).where(User.email == body.email.lower())).first():
        raise HTTPException(409, "A user with this email already exists")
    tenant = db.get(Tenant, p.tenant_id)
    if tenant and tenant.plan == "trial":
        limit = get_settings().trial_max_users
        if db.scalar(select(func.count()).select_from(User).where(User.tenant_id == p.tenant_id)) >= limit:
            raise HTTPException(403, f"Trial organisations can have up to {limit} users. Contact us to upgrade.")
    pw = _temp_password()
    u = User(tenant_id=p.tenant_id, email=body.email.lower(), name=body.name, role=body.role, password_hash=hash_password(pw))
    db.add(u)
    db.flush()
    audit.record(db, "user.created", resource_type="user", resource_id=u.id, data={"role": body.role}, **p.audit_kwargs())
    db.commit()
    return to_dict(u, extra={"temporary_password": pw,
                             "note": "Share this one-time password securely; the user should change it at first sign-in."})


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserPatch, p: Principal = Depends(require("users.manage")), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u or (u.tenant_id != p.tenant_id and not p.can("platform.manage")):
        raise HTTPException(404, "User not found")
    if u.id == p.user.id and (body.role or body.is_active is False):
        raise HTTPException(400, "You cannot change your own role or deactivate yourself")
    if role_rank(u.role) > role_rank(p.role):
        raise HTTPException(403, "You cannot modify a user above your role")
    if body.role:
        _check_role_assignable(p, body.role)
        u.role = body.role
        u.token_version += 1
    if body.is_active is not None:
        u.is_active = body.is_active
        u.token_version += 1
    if body.name:
        u.name = body.name
    audit.record(db, "user.updated", resource_type="user", resource_id=u.id, data=body.model_dump(exclude_unset=True),
                 **p.audit_kwargs())
    db.commit()
    return to_dict(u)


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: str, p: Principal = Depends(require("users.manage")), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u or u.tenant_id != p.tenant_id or role_rank(u.role) > role_rank(p.role):
        raise HTTPException(404, "User not found")
    pw = _temp_password()
    u.password_hash, u.token_version, u.locked_until = hash_password(pw), u.token_version + 1, None
    audit.record(db, "user.password_reset", resource_type="user", resource_id=u.id, **p.audit_kwargs())
    db.commit()
    return {"temporary_password": pw}


# ------------------------------------------------------------------------------------------ tenants
@router.get("/tenant")
def tenant(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    return to_dict(db.get(Tenant, p.tenant_id))


@router.patch("/tenant")
def update_tenant(body: TenantPatch, p: Principal = Depends(require("tenant.manage")), db: Session = Depends(get_db)):
    t = db.get(Tenant, p.tenant_id)
    data = body.model_dump(exclude_unset=True)
    if "status" in data and not p.can("platform.manage"):
        raise HTTPException(403, "Only platform administrators can change tenant status")
    for k, v in data.items():
        setattr(t, k, v)
    audit.record(db, "tenant.updated", resource_type="tenant", resource_id=t.id, data=data, **p.audit_kwargs())
    db.commit()
    return to_dict(t)


@router.get("/tenants")
def tenants(p: Principal = Depends(require("platform.manage")), db: Session = Depends(get_db)):
    out = []
    for t in db.scalars(select(Tenant).order_by(Tenant.created_at)):
        users_n = db.scalar(select(func.count()).select_from(User).where(User.tenant_id == t.id))
        projects_n = db.scalar(select(func.count()).select_from(Project).where(Project.tenant_id == t.id))
        out.append(to_dict(t, extra={"users": users_n, "projects": projects_n}))
    return out


@router.post("/tenants", status_code=201)
def create_tenant(body: TenantIn, p: Principal = Depends(require("platform.manage")), db: Session = Depends(get_db)):
    if db.scalars(select(User).where(User.email == body.owner_email.lower())).first():
        raise HTTPException(409, "Owner email already in use")
    slug = slugify(body.name)
    if db.scalars(select(Tenant).where(Tenant.slug == slug)).first():
        raise HTTPException(409, "An organisation with this name exists")
    t = Tenant(name=body.name, slug=slug, plan=body.plan)
    db.add(t)
    db.flush()
    pw = _temp_password()
    u = User(tenant_id=t.id, email=body.owner_email.lower(), name=body.owner_name, role="org_owner", password_hash=hash_password(pw))
    db.add(u)
    ensure_policies(db, t.id)
    audit.record(db, "tenant.created", resource_type="tenant", resource_id=t.id, **p.audit_kwargs())
    db.commit()
    return to_dict(t, extra={"owner_email": u.email, "temporary_password": pw})


# ------------------------------------------------------------------------------------------ policies
@router.get("/policies")
def policies(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    ensure_policies(db, p.tenant_id)
    db.commit()
    return many(db.scalars(select(Policy).where(Policy.tenant_id == p.tenant_id).order_by(Policy.key)))


@router.put("/policies/{key}")
def set_policy(key: str, body: PolicyIn, p: Principal = Depends(require("tenant.manage")), db: Session = Depends(get_db)):
    pol = db.scalars(select(Policy).where(Policy.tenant_id == p.tenant_id, Policy.key == key)).first()
    if not pol:
        raise HTTPException(404, "Unknown policy")
    if key == "deployment.require_approval" and body.value.get("value") is not True:
        raise HTTPException(422, "Production deployment approval cannot be disabled")
    pol.value = body.value
    audit.record(db, "policy.updated", resource_type="policy", resource_id=key, data=body.value, **p.audit_kwargs())
    db.commit()
    return to_dict(pol)


# ------------------------------------------------------------------------------------------ agents
@router.get("/agents")
def agents(p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    caps = {c.key: to_dict(c) for c in db.scalars(select(AgentCapability))}
    out = []
    for a in db.scalars(select(Agent).order_by(Agent.name)):
        v = db.scalars(select(AgentVersion).where(AgentVersion.agent_id == a.id, AgentVersion.is_current.is_(True))).first()
        out.append(to_dict(a, extra={"version": v.version if v else None,
                                     "capability_details": [caps[c] for c in a.capabilities if c in caps]}))
    return {"agents": out, "capabilities": list(caps.values())}


@router.patch("/agents/{agent_id}")
def toggle_agent(agent_id: str, body: dict, p: Principal = Depends(require("agents.manage")), db: Session = Depends(get_db)):
    a = db.get(Agent, agent_id)
    if not a:
        raise HTTPException(404, "Agent not found")
    if not p.can("platform.manage"):
        raise HTTPException(403, "Global agents are managed by the platform team")
    status = body.get("status")
    if status not in ("active", "disabled"):
        raise HTTPException(422, "status must be active or disabled")
    a.status = status
    audit.record(db, "agent.updated", resource_type="agent", resource_id=a.id, data={"status": status}, **p.audit_kwargs())
    db.commit()
    return to_dict(a)


# ------------------------------------------------------------------------------------------ audit & usage
@router.get("/audit")
def audit_log(action: str | None = None, limit: int = 200, p: Principal = Depends(require("audit.view")),
              db: Session = Depends(get_db)):
    stmt = select(AuditEvent)
    if not p.can("platform.manage"):
        stmt = stmt.where(AuditEvent.tenant_id == p.tenant_id)
    if action:
        stmt = stmt.where(AuditEvent.action.ilike(f"{action[:60]}%"))
    return many(db.scalars(stmt.order_by(AuditEvent.created_at.desc()).limit(min(limit, 1000))))


@router.get("/usage")
def usage(days: int = 30, p: Principal = Depends(require("billing.view")), db: Session = Depends(get_db)):
    since = datetime.now(timezone.utc) - timedelta(days=min(days, 365))
    rows = db.execute(select(UsageRecord.kind, func.sum(UsageRecord.quantity), func.sum(UsageRecord.cost_usd))
                      .where(UsageRecord.tenant_id == p.tenant_id, UsageRecord.created_at >= since)
                      .group_by(UsageRecord.kind)).all()
    by_project = db.execute(select(Project.name, func.sum(UsageRecord.cost_usd))
                            .join(Project, Project.id == UsageRecord.project_id)
                            .where(UsageRecord.tenant_id == p.tenant_id, UsageRecord.created_at >= since)
                            .group_by(Project.name).order_by(func.sum(UsageRecord.cost_usd).desc()).limit(20)).all()
    daily = db.execute(select(func.date(UsageRecord.created_at), func.sum(UsageRecord.cost_usd))
                       .where(UsageRecord.tenant_id == p.tenant_id, UsageRecord.created_at >= since)
                       .group_by(func.date(UsageRecord.created_at)).order_by(func.date(UsageRecord.created_at))).all()
    t = db.get(Tenant, p.tenant_id)
    total = round(sum(c or 0 for _, _, c in rows), 4)
    return {
        "period_days": days, "total_usd": total, "monthly_budget_usd": t.monthly_budget_usd,
        "by_kind": [{"kind": k, "quantity": q, "cost_usd": round(c or 0, 4)} for k, q, c in rows],
        "by_project": [{"project": n, "cost_usd": round(c or 0, 4)} for n, c in by_project],
        "daily": [{"date": str(d), "cost_usd": round(c or 0, 4)} for d, c in daily],
        "note": "Model costs are metered from provider-reported token usage at list prices; reconcile with provider invoices.",
    }


# ------------------------------------------------------------------------------------------- local model check
@router.post("/models/local-check", status_code=202)
def start_local_model_check(p: Principal = Depends(require("platform.manage")), db: Session = Depends(get_db)):
    """Load every local model at the production context and measure speed and memory (runs on the jobs service)."""
    from ..models import BackgroundJob

    job = BackgroundJob(tenant_id=p.tenant_id, kind="model_check", payload={}, max_attempts=1)
    db.add(job)
    audit.record(db, "platform.model_check", **p.audit_kwargs())
    db.commit()
    from ..services import orchestrator

    orchestrator.signal("jobs")
    return to_dict(job)


@router.get("/models/local-check/{job_id}")
def local_model_check(job_id: str, p: Principal = Depends(require("platform.manage")), db: Session = Depends(get_db)):
    from ..models import BackgroundJob

    job = db.get(BackgroundJob, job_id)
    if not job or job.kind != "model_check":
        raise HTTPException(404, "Not found")
    return to_dict(job)
