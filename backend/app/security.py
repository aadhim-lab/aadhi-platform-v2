"""Password hashing, session tokens and at-rest encryption of credentials."""
from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings

_ph = PasswordHasher()
ALGO = "HS256"
COOKIE_NAME = "asf_session"


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def validate_password_strength(password: str) -> None:
    problems = []
    if len(password) < 12:
        problems.append("at least 12 characters")
    if not any(c.islower() for c in password) or not any(c.isupper() for c in password):
        problems.append("upper and lower case letters")
    if not any(c.isdigit() for c in password):
        problems.append("a number")
    if problems:
        raise ValueError("Password needs " + ", ".join(problems))


def create_access_token(user_id: str, tenant_id: str, role: str, token_version: int, mfa: bool = True) -> str:
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "tid": tenant_id,
        "role": role,
        "ver": token_version,
        "mfa": mfa,
        "iat": now,
        "exp": now + timedelta(minutes=s.access_token_minutes if mfa else 10),
        "iss": "asf",
    }
    return jwt.encode(payload, s.secret_key, algorithm=ALGO)


def create_purpose_token(user_id: str, purpose: str, token_version: int, hours: int = 48) -> str:
    """Single-purpose signed token (e.g. email verification). Uses its own issuer, so it can never act as a session."""
    now = datetime.now(timezone.utc)
    payload = {"sub": user_id, "ver": token_version, "iat": now, "exp": now + timedelta(hours=hours), "iss": f"asf:{purpose}"}
    return jwt.encode(payload, get_settings().secret_key, algorithm=ALGO)


def decode_purpose_token(token: str, purpose: str) -> dict:
    return jwt.decode(token, get_settings().secret_key, algorithms=[ALGO], issuer=f"asf:{purpose}")


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, get_settings().secret_key, algorithms=[ALGO], issuer="asf")


def _fernet() -> Fernet:
    s = get_settings()
    key = s.encryption_key
    if not key:
        key = base64.urlsafe_b64encode(hashlib.sha256(("enc:" + s.secret_key).encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str | None) -> str:
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:  # key rotated or tampered
        raise ValueError("Stored credential cannot be decrypted") from exc


def mask(value: str) -> str:
    if not value:
        return ""
    return value[:4] + "…" + value[-2:] if len(value) > 8 else "••••"
