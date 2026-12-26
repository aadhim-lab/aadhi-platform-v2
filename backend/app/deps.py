from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .db import get_db
from .models import Project, User
from .rbac import is_platform_role, role_permissions
from .security import COOKIE_NAME, decode_access_token


@dataclass
class Principal:
    user: User
    tenant_id: str
    role: str
    permissions: set[str]
    ip: str
    correlation_id: str

    @property
    def is_platform(self) -> bool:
        return is_platform_role(self.role)

    def can(self, perm: str) -> bool:
        return perm in self.permissions

    def audit_kwargs(self) -> dict:
        return {
            "tenant_id": self.tenant_id,
            "actor_id": self.user.id,
            "actor_label": self.user.email,
            "ip": self.ip,
            "correlation_id": self.correlation_id,
        }


def _token_from_request(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:]
    return request.cookies.get(COOKIE_NAME)


def get_principal(request: Request, db: Session = Depends(get_db), allow_pending_mfa: bool = False) -> Principal:
    token = _token_from_request(request)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        claims = decode_access_token(token)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired or invalid") from None
    user = db.get(User, claims["sub"])
    if not user or not user.is_active or user.token_version != claims.get("ver"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session revoked")
    if not claims.get("mfa", True) and not allow_pending_mfa:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "MFA verification required")
    return Principal(
        user=user,
        tenant_id=user.tenant_id,
        role=user.role,
        permissions=role_permissions(user.role),
        ip=request.client.host if request.client else "",
        correlation_id=getattr(request.state, "correlation_id", ""),
    )


def require(perm: str):
    def checker(p: Principal = Depends(get_principal)) -> Principal:
        if not p.can(perm):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {perm}")
        return p

    return checker


def get_project_for(db: Session, p: Principal, project_id: str) -> Project:
    """Resource-level, tenant-scoped project lookup. Cross-tenant ids return 404, never 403."""
    proj = db.get(Project, project_id)
    if not proj or (proj.tenant_id != p.tenant_id and not p.is_platform):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    return proj
