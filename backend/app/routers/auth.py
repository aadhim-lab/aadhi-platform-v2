from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import to_dict
from ..config import get_settings
from ..db import get_db
from ..deps import Principal, get_principal
from ..models import Tenant, User
from ..rbac import ROLES, role_permissions
from ..security import (
    COOKIE_NAME,
    create_access_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    validate_password_strength,
    verify_password,
)
from ..seed import ensure_policies, slugify

router = APIRouter(prefix="/auth", tags=["auth"])
LOCK_AFTER = 5


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    otp: str | None = None


class RegisterIn(BaseModel):
    organisation: str = Field(min_length=2, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=12, max_length=256)


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=12, max_length=256)


class OtpIn(BaseModel):
    code: str = Field(min_length=6, max_length=8)


def user_payload(u: User, db: Session) -> dict:
    tenant = db.get(Tenant, u.tenant_id)
    return to_dict(u, extra={
        "permissions": sorted(role_permissions(u.role)),
        "role_name": ROLES.get(u.role, {}).get("name", u.role),
        "tenant": {"id": tenant.id, "name": tenant.name, "slug": tenant.slug, "plan": tenant.plan} if tenant else None,
    })


def _set_cookie(resp: Response, token: str) -> None:
    s = get_settings()
    resp.set_cookie(COOKIE_NAME, token, httponly=True, secure=s.cookie_secure, samesite="lax",
                    max_age=s.access_token_minutes * 60, path="/")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else ""
    user = db.scalars(select(User).where(User.email == body.email.lower())).first()
    now = datetime.now(timezone.utc)
    if user and user.locked_until and user.locked_until > now:
        raise HTTPException(423, "Account temporarily locked after failed attempts. Try again in 15 minutes.")
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        if user:
            user.failed_logins += 1
            if user.failed_logins >= LOCK_AFTER:
                user.locked_until = now + timedelta(minutes=15)
                user.failed_logins = 0
            audit.record(db, "auth.login_failed", tenant_id=user.tenant_id, actor_id=user.id, actor_label=user.email, ip=ip)
            db.commit()
        raise HTTPException(401, "Invalid email or password")
    if user.mfa_enabled:
        if not body.otp:
            raise HTTPException(401, "mfa_required")
        if not pyotp.TOTP(decrypt_secret(user.mfa_secret_enc)).verify(body.otp, valid_window=1):
            audit.record(db, "auth.mfa_failed", tenant_id=user.tenant_id, actor_id=user.id, actor_label=user.email, ip=ip)
            db.commit()
            raise HTTPException(401, "Invalid verification code")
    user.failed_logins = 0
    user.last_login_at = now
    token = create_access_token(user.id, user.tenant_id, user.role, user.token_version)
    audit.record(db, "auth.login", tenant_id=user.tenant_id, actor_id=user.id, actor_label=user.email, ip=ip)
    db.commit()
    _set_cookie(response, token)
    return {"user": user_payload(user, db)}


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    if not get_settings().allow_signup:
        raise HTTPException(403, "Self-service sign-up is disabled. Ask an administrator for an invitation.")
    try:
        validate_password_strength(body.password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if db.scalars(select(User).where(User.email == body.email.lower())).first():
        raise HTTPException(409, "An account with this email already exists")
    slug = slugify(body.organisation)
    while db.scalars(select(Tenant).where(Tenant.slug == slug)).first():
        slug = f"{slug}-{datetime.now().microsecond % 1000}"
    t = Tenant(name=body.organisation, slug=slug, plan="trial", monthly_budget_usd=100.0)
    db.add(t)
    db.flush()
    u = User(tenant_id=t.id, email=body.email.lower(), name=body.name, password_hash=hash_password(body.password), role="org_owner")
    db.add(u)
    ensure_policies(db, t.id)
    db.flush()
    audit.record(db, "tenant.created", tenant_id=t.id, actor_id=u.id, actor_label=u.email,
                 ip=request.client.host if request.client else "")
    db.commit()
    _set_cookie(response, create_access_token(u.id, t.id, u.role, u.token_version))
    return {"user": user_payload(u, db)}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return user_payload(p.user, db)


@router.post("/password")
def change_password(body: PasswordIn, response: Response, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not verify_password(body.current_password, p.user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    try:
        validate_password_strength(body.new_password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    p.user.password_hash = hash_password(body.new_password)
    p.user.token_version += 1  # revoke other sessions
    audit.record(db, "auth.password_changed", **p.audit_kwargs())
    db.commit()
    _set_cookie(response, create_access_token(p.user.id, p.tenant_id, p.role, p.user.token_version))
    return {"ok": True}


@router.post("/mfa/setup")
def mfa_setup(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if p.user.mfa_enabled:
        raise HTTPException(400, "MFA is already enabled")
    secret = pyotp.random_base32()
    p.user.mfa_secret_enc = encrypt_secret(secret)
    db.commit()
    uri = pyotp.TOTP(secret).provisioning_uri(name=p.user.email, issuer_name="ASF")
    return {"secret": secret, "otpauth_uri": uri}


@router.post("/mfa/enable")
def mfa_enable(body: OtpIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not p.user.mfa_secret_enc or not pyotp.TOTP(decrypt_secret(p.user.mfa_secret_enc)).verify(body.code, valid_window=1):
        raise HTTPException(400, "Invalid verification code")
    p.user.mfa_enabled = True
    audit.record(db, "auth.mfa_enabled", **p.audit_kwargs())
    db.commit()
    return {"ok": True}


@router.post("/mfa/disable")
def mfa_disable(body: OtpIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if not p.user.mfa_enabled or not pyotp.TOTP(decrypt_secret(p.user.mfa_secret_enc)).verify(body.code, valid_window=1):
        raise HTTPException(400, "Invalid verification code")
    p.user.mfa_enabled = False
    p.user.mfa_secret_enc = None
    audit.record(db, "auth.mfa_disabled", **p.audit_kwargs())
    db.commit()
    return {"ok": True}
