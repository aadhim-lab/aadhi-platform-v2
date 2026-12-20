"""Idempotent reference data and bootstrap owner."""
from __future__ import annotations

import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    Agent,
    AgentCapability,
    AgentVersion,
    Permission,
    Policy,
    Role,
    RolePermission,
    Tenant,
    User,
)
from .rbac import PERMISSIONS, ROLES
from .security import hash_password
from .services.catalog import AGENTS, CAPABILITIES, system_prompt_for

log = logging.getLogger("asf.seed")
AGENT_VERSION = "1.0.0"

DEFAULT_POLICIES = {
    "delivery.push_mode": ({"mode": "pr_first"}, "Mode A: feature branch + pull request. Direct pushes require an explicit policy."),
    "execution.max_correction_cycles": ({"value": 2}, "Maximum autonomous build-review-correct cycles per gate."),
    "execution.max_attempts": ({"value": 3}, "Retries per task before it is reported as a blocker."),
    "deployment.require_approval": ({"value": True}, "Production deployment always needs an approval."),
    "budget.alert_threshold": ({"percent": 80}, "Notify when a project reaches this share of its budget."),
}


def seed_reference(db: Session) -> None:
    for key, desc in PERMISSIONS.items():
        if not db.get(Permission, key):
            db.add(Permission(key=key, description=desc))
    db.flush()
    for key, r in ROLES.items():
        role = db.get(Role, key)
        if not role:
            role = Role(key=key, name=r["name"], scope=r["scope"], rank=r["rank"])
            db.add(role)
            db.flush()
        existing = set(db.scalars(select(RolePermission.permission_key).where(RolePermission.role_key == key)))
        for p in r["perms"]:
            if p not in existing:
                db.add(RolePermission(role_key=key, permission_key=p))
    for key, name, cat, desc in CAPABILITIES:
        if not db.get(AgentCapability, key):
            db.add(AgentCapability(key=key, name=name, category=cat, description=desc))
    for a in AGENTS:
        agent = db.scalars(select(Agent).where(Agent.key == a["key"])).first()
        if not agent:
            agent = Agent(key=a["key"], name=a["name"], description=a["description"], capabilities=a["capabilities"],
                          color=a["color"])
            db.add(agent)
            db.flush()
        if not db.scalars(select(AgentVersion).where(AgentVersion.agent_id == agent.id, AgentVersion.version == AGENT_VERSION)).first():
            for v in db.scalars(select(AgentVersion).where(AgentVersion.agent_id == agent.id)):
                v.is_current = False
            db.add(AgentVersion(agent_id=agent.id, version=AGENT_VERSION, system_prompt=system_prompt_for(a), is_current=True))
    db.commit()


def ensure_policies(db: Session, tenant_id: str) -> None:
    for key, (value, desc) in DEFAULT_POLICIES.items():
        if not db.scalars(select(Policy).where(Policy.tenant_id == tenant_id, Policy.key == key)).first():
            db.add(Policy(tenant_id=tenant_id, key=key, value=value, description=desc))


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "org"


def bootstrap_owner(db: Session) -> None:
    s = get_settings()
    if db.scalars(select(User).limit(1)).first() or not (s.bootstrap_email and s.bootstrap_password):
        return
    tenant = Tenant(name=s.bootstrap_org, slug=slugify(s.bootstrap_org), plan="enterprise")
    db.add(tenant)
    db.flush()
    db.add(User(tenant_id=tenant.id, email=s.bootstrap_email.lower(), name="Platform Owner",
                password_hash=hash_password(s.bootstrap_password), role="platform_owner"))
    ensure_policies(db, tenant.id)
    db.commit()
    log.info("bootstrap.owner_created", extra={"email": s.bootstrap_email})


def run() -> None:
    from .db import SessionLocal

    with SessionLocal() as db:
        seed_reference(db)
        bootstrap_owner(db)


if __name__ == "__main__":
    run()
