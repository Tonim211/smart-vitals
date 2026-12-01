"""Authentication and role-based access control (R5).

* Passwords: bcrypt (salted, adaptive cost) — never stored or logged in plain text.
* Sessions: short-lived JWT (HS256) carrying the clinician ID and role; the patient list is looked
  up from the database on every request, so re-assigning a patient takes effect immediately.
* Authorisation: every patient-scoped route goes through ``require_patient`` → 403 + audit entry.
* Devices: HTTP ingest requires an ``X-Device-Key`` header (constant-time comparison).
"""
from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

ALGORITHM = "HS256"


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:
        return False


def create_token(clinician_id: str, role: str, secret: str, minutes: int) -> tuple[str, datetime]:
    exp = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    token = jwt.encode({"sub": clinician_id, "role": role, "exp": exp, "iat": datetime.now(timezone.utc)}, secret, algorithm=ALGORITHM)
    return token, exp


def decode_token(token: str, secret: str) -> dict:
    """Raises ``jwt.PyJWTError`` on a bad signature, malformed token or expiry."""
    return jwt.decode(token, secret, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})


def device_key_ok(presented: str | None, expected: str) -> bool:
    return bool(presented) and hmac.compare_digest(presented.encode(), expected.encode())
