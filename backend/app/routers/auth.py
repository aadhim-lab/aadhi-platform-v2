from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
import pyotp
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import to_dict
from ..config import get_settings
from ..db import get_db
from ..deps import Principal, get_principal
from ..mailer import send_mail_safely, verification_email
from ..middleware import client_ip
from ..models import Tenant, User
from ..rbac import ROLES, role_permissions
from ..security import (
    COOKIE_NAME,
    create_access_token,
    create_purpose_token,
    decode_purpose_token,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    validate_password_strength,
    verify_password,
)
from ..seed import ensure_policies, slugify
from .quotes import show_prices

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
    accept_terms: bool = False
    website: str | None = Field(default=None, max_length=200)  # honeypot: real people never fill this


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=2000)


class EmailIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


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
        "show_prices": show_prices(u.role),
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
    if not user.email_verified:
        raise HTTPException(403, "email_not_verified")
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


def _signup_quota_exceeded(ip: str) -> bool:
    """At most N sign-ups per client IP per day (Redis; skipped if Redis is unavailable)."""
    s = get_settings()
    try:
        import redis

        r = redis.Redis.from_url(s.redis_url, socket_timeout=1)
        key = f"asf:signup:{ip}:{datetime.now(timezone.utc):%Y%m%d}"
        n = r.incr(key)
        if n == 1:
            r.expire(key, 90000)
        return int(n) > s.signup_per_ip_per_day
    except Exception:  # noqa: BLE001
        return False


def _send_verification(background: BackgroundTasks, u: User) -> None:
    s = get_settings()
    link = f"{s.public_url.rstrip('/')}/verify-email?token={create_purpose_token(u.id, 'verify', u.token_version)}"
    subject, text, html = verification_email(u.name, link)
    background.add_task(send_mail_safely, u.email, subject, text, html)


@router.get("/config")
def auth_config():
    """Public: what the sign-in and sign-up pages should offer."""
    s = get_settings()
    return {
        "signup_enabled": s.allow_signup and not (s.signup_email_verification == "required" and not s.smtp_configured),
        "email_verification": s.verify_signup_email,
        "trial": {"max_projects": s.trial_max_projects, "monthly_budget_usd": s.trial_monthly_budget_usd,
                  "max_users": s.trial_max_users},
    }


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, background: BackgroundTasks,
             db: Session = Depends(get_db)):
    s = get_settings()
    if not s.allow_signup:
        raise HTTPException(403, "Self-service sign-up is disabled. Ask an administrator for an invitation.")
    if s.signup_email_verification == "required" and not s.smtp_configured:
        raise HTTPException(503, "Sign-up is temporarily unavailable. Please try again later.")
    if body.website:  # honeypot tripped: answer like a success, create nothing
        return {"verification_required": True, "email": str(body.email).lower()}
    if not body.accept_terms:
        raise HTTPException(422, "Please accept the terms of use to continue")
    try:
        validate_password_strength(body.password)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    ip = client_ip(request)
    if db.scalars(select(User).where(User.email == body.email.lower())).first():
        raise HTTPException(409, "An account with this email already exists. Sign in instead.")
    if _signup_quota_exceeded(ip):
        raise HTTPException(429, "Too many sign-ups from this network today. Try again tomorrow.")
    slug = slugify(body.organisation)
    while db.scalars(select(Tenant).where(Tenant.slug == slug)).first():
        slug = f"{slug}-{datetime.now().microsecond % 1000}"
    t = Tenant(name=body.organisation, slug=slug, plan="trial", monthly_budget_usd=s.trial_monthly_budget_usd,
               max_concurrent_tasks=2, settings={"source": "self_service"})
    db.add(t)
    db.flush()
    verify = s.verify_signup_email
    u = User(tenant_id=t.id, email=body.email.lower(), name=body.name, password_hash=hash_password(body.password),
             role="org_owner", email_verified=not verify)
    db.add(u)
    ensure_policies(db, t.id)
    db.flush()
    audit.record(db, "tenant.signed_up", tenant_id=t.id, actor_id=u.id, actor_label=u.email, ip=ip,
                 data={"verification": verify})
    db.commit()
    if verify:
        _send_verification(background, u)
        return {"verification_required": True, "email": u.email}
    _set_cookie(response, create_access_token(u.id, t.id, u.role, u.token_version))
    return {"user": user_payload(u, db)}


@router.post("/verify-email")
def verify_email(body: TokenIn, request: Request, response: Response, db: Session = Depends(get_db)):
    try:
        claims = decode_purpose_token(body.token, "verify")
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(400, "This link has expired. Request a new one from the sign-in page.") from e
    except jwt.PyJWTError as e:
        raise HTTPException(400, "This link is not valid.") from e
    u = db.get(User, claims.get("sub"))
    if not u or not u.is_active or u.token_version != claims.get("ver"):
        raise HTTPException(400, "This link is not valid.")
    if not u.email_verified:
        u.email_verified = True
        audit.record(db, "auth.email_verified", tenant_id=u.tenant_id, actor_id=u.id, actor_label=u.email, ip=client_ip(request))
    u.last_login_at = datetime.now(timezone.utc)
    db.commit()
    _set_cookie(response, create_access_token(u.id, u.tenant_id, u.role, u.token_version))
    return {"user": user_payload(u, db)}


@router.post("/resend-verification")
def resend_verification(body: EmailIn, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Always answers the same way, so it cannot be used to discover which emails have accounts."""
    u = db.scalars(select(User).where(User.email == body.email.lower())).first()
    if u and u.is_active and not u.email_verified and get_settings().smtp_configured:
        _send_verification(background, u)
    return {"ok": True}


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
