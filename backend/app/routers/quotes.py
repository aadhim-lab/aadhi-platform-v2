"""Request a quote: customers ask for a price instead of seeing price amounts; the platform team replies."""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..api_utils import to_dict
from ..config import get_settings
from ..db import get_db
from ..deps import Principal, get_principal, get_project_for, require
from ..mailer import MailNotConfigured, send_mail
from ..models import Project, QuoteRequest, Tenant, User, utcnow
from ..rbac import ROLES

log = logging.getLogger("asf.quotes")
router = APIRouter(tags=["quotes"])

# Platform roles that receive and answer quote requests.
ANSWERING_ROLES = ("platform_owner", "platform_super_admin")


class QuoteIn(BaseModel):
    project_id: str | None = Field(default=None, max_length=32)
    topic: Literal["project", "plan", "budget"] = "project"
    message: str = Field(default="", max_length=4000)


class ReplyIn(BaseModel):
    status: Literal["open", "quoted", "closed"] = "quoted"
    reply: str = Field(default="", max_length=8000)


def _out(db: Session, q: QuoteRequest) -> dict:
    project = db.get(Project, q.project_id) if q.project_id else None
    tenant = db.get(Tenant, q.tenant_id)
    return to_dict(q, extra={"project_name": project.name if project else "",
                             "organisation": tenant.name if tenant else ""})


def _mail(to: list[str], subject: str, text: str) -> int:
    sent = 0
    for addr in dict.fromkeys(a.strip() for a in to if a and a.strip()):
        try:
            send_mail(addr, subject, text)
            sent += 1
        except MailNotConfigured:
            return sent
        except Exception:  # best effort: the request is saved and shown in the app either way
            log.warning("quote email failed", extra={"to_domain": addr.rsplit("@", 1)[-1]})
    return sent


@router.post("/quotes", status_code=201)
def request_quote(body: QuoteIn, p: Principal = Depends(require("projects.view")), db: Session = Depends(get_db)):
    project = get_project_for(db, p, body.project_id) if body.project_id else None
    open_count = db.scalar(select(QuoteRequest.id).where(
        QuoteRequest.tenant_id == p.tenant_id, QuoteRequest.requested_by == p.user.id,
        QuoteRequest.status == "open", QuoteRequest.project_id == (project.id if project else None)).limit(1))
    if open_count:
        raise HTTPException(409, "You already have an open quote request for this. We will reply soon.")
    q = QuoteRequest(tenant_id=p.tenant_id, project_id=project.id if project else None, requested_by=p.user.id,
                     contact_email=p.user.email, topic=body.topic, message=body.message.strip())
    db.add(q)
    db.flush()
    audit.record(db, "quote.requested", resource_type="quote_request", resource_id=q.id, **p.audit_kwargs())

    tenant = db.get(Tenant, p.tenant_id)
    what = f"project “{project.name}”" if project else f"the {body.topic}"
    title = f"Quote requested: {tenant.name if tenant else 'a customer'} for {what}"
    staff = db.scalars(select(User).where(User.role.in_(ANSWERING_ROLES), User.is_active.is_(True))).all()
    for u in staff:
        audit.notify(db, u.tenant_id, title, body=body.message[:500], link="/admin?tab=quotes", kind="info",
                     user_id=u.id)
    db.commit()

    s = get_settings()
    lines = [title, "", f"From: {p.user.name} <{p.user.email}>", f"Organisation: {tenant.name if tenant else ''}"]
    if project:
        lines.append(f"Project: {project.name}")
    lines += ["", body.message or "(no message)", "", f"Reply in ASF: {s.public_url.rstrip('/')}/admin?tab=quotes"]
    _mail([*(s.quote_inbox.split(",") if s.quote_inbox else []), *(u.email for u in staff)], title, "\n".join(lines))
    return _out(db, q)


@router.get("/quotes")
def list_quotes(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Platform staff see every request; customers see their organisation's own."""
    stmt = select(QuoteRequest).order_by(QuoteRequest.created_at.desc()).limit(200)
    if not p.is_platform:
        stmt = stmt.where(QuoteRequest.tenant_id == p.tenant_id)
    return [_out(db, q) for q in db.scalars(stmt)]


@router.patch("/quotes/{quote_id}")
def reply(quote_id: str, body: ReplyIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    if p.user.role not in ANSWERING_ROLES:
        raise HTTPException(403, "Only the platform team can answer quote requests")
    q = db.get(QuoteRequest, quote_id)
    if not q:
        raise HTTPException(404, "Quote request not found")
    q.status, q.reply = body.status, body.reply.strip()
    q.replied_by, q.replied_at = p.user.id, utcnow()
    audit.record(db, "quote.answered", resource_type="quote_request", resource_id=q.id,
                 data={"status": q.status}, **{**p.audit_kwargs(), "tenant_id": q.tenant_id})
    if q.requested_by and q.reply:
        audit.notify(db, q.tenant_id, "Your quote is ready" if q.status == "quoted" else "Update on your quote request",
                     body=q.reply[:500], link="/admin?tab=quotes", user_id=q.requested_by)
    db.commit()
    if q.reply and q.contact_email:
        _mail([q.contact_email], "Your ASF quote" if q.status == "quoted" else "Update on your ASF quote request",
              f"{q.reply}\n\nSee it in ASF: {get_settings().public_url.rstrip('/')}/admin?tab=quotes")
    return _out(db, q)


def show_prices(role: str) -> bool:
    """Price amounts are for the platform team; customers get "Request a quote" unless configured otherwise."""
    return ROLES.get(role, {}).get("scope") == "platform" or get_settings().show_prices_to_customers
