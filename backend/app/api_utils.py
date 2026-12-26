from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import inspect

SENSITIVE = {"password_hash", "mfa_secret_enc", "token_enc", "api_key_enc", "credentials_enc", "secrets_enc", "path"}


def to_dict(obj: Any, exclude: set[str] | None = None, extra: dict | None = None) -> dict:
    if obj is None:
        return {}
    ex = SENSITIVE | (exclude or set())
    out = {}
    for c in inspect(obj).mapper.column_attrs:
        if c.key in ex:
            continue
        v = getattr(obj, c.key)
        out[c.key] = v.isoformat() if isinstance(v, datetime) else v
    if extra:
        out.update(extra)
    return out


def many(items, **kw) -> list[dict]:
    return [to_dict(i, **kw) for i in items]


def not_found(what: str = "Resource") -> HTTPException:
    return HTTPException(404, f"{what} not found")


def bad_request(msg: str) -> HTTPException:
    return HTTPException(400, msg)
