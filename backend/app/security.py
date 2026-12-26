"""Password hashing (PBKDF2-SHA512, stdlib) and JWT access tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timezone

import jwt

from .config import get_settings

_ITERATIONS = 210_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha512${_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha512":
        return False
    dk = hashlib.pbkdf2_hmac("sha512", password.encode(), base64.b64decode(salt_b64), int(iters))
    return hmac.compare_digest(dk, base64.b64decode(hash_b64))


# Checked when no account matches, so that a failed sign-in takes the same time either way.
_NO_ACCOUNT = f"pbkdf2_sha512${_ITERATIONS}${base64.b64encode(bytes(16)).decode()}${base64.b64encode(bytes(64)).decode()}"


def verify_login(password: str, stored: str | None) -> bool:
    return verify_password(password, stored or _NO_ACCOUNT) and stored is not None


def create_token(user_id: str, tenant_id: str, token_version: int, session_id: str, expires_at: datetime) -> str:
    payload = {"sub": user_id, "tid": tenant_id, "ver": token_version, "sid": session_id,
               "iat": datetime.now(timezone.utc), "exp": expires_at}
    return jwt.encode(payload, get_settings().jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
