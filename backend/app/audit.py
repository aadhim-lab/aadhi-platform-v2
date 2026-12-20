from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditEvent, Notification

_SECRET_PATTERNS = [
    re.compile(r"(gh[pousr]_[A-Za-z0-9]{20,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{20,})"),
    re.compile(r"(sk-[A-Za-z0-9\-_]{16,})"),
    re.compile(r"(AKIA[0-9A-Z]{16})"),
    re.compile(r"(?i)(password|secret|token|api[_-]?key)\s*[:=]\s*\S+"),
]


def redact(text: str) -> str:
    """Strip credentials from anything written to logs, messages or audit trails."""
    if not text:
        return text
    for pat in _SECRET_PATTERNS:
        text = pat.sub(lambda m: m.group(0)[:6] + "[REDACTED]", text)
    return text


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: ("[REDACTED]" if any(s in k.lower() for s in ("password", "token", "secret", "api_key")) else _redact_obj(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return redact(obj)
    return obj


def record(
    db: Session,
    action: str,
    *,
    tenant_id: str | None,
    actor_id: str | None = None,
    actor_label: str = "",
    resource_type: str = "",
    resource_id: str = "",
    ip: str = "",
    correlation_id: str = "",
    data: dict | None = None,
) -> AuditEvent:
    ev = AuditEvent(
        tenant_id=tenant_id,
        actor_id=actor_id,
        actor_label=actor_label,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip=ip,
        correlation_id=correlation_id,
        data=_redact_obj(data or {}),
    )
    db.add(ev)
    return ev


def notify(db: Session, tenant_id: str, title: str, body: str = "", link: str = "", kind: str = "info",
           user_id: str | None = None) -> None:
    db.add(Notification(tenant_id=tenant_id, user_id=user_id, title=title, body=redact(body), link=link, kind=kind))
