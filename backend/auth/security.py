"""Argon2id password hashing, password strength policy, JWT tokens, and CSRF helpers."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .config import JWT_ALGORITHM, JWT_AUDIENCE, JWT_ISSUER, get_auth_config

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128

_PASSWORD_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# CSPRNG runtime dummy hash used so unknown-email login checks take uniform Argon2id work.
_DUMMY_ARGON2_HASH = _PASSWORD_HASHER.hash(secrets.token_urlsafe(32))

_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"\d")
_SPECIAL_RE = re.compile(r"[^A-Za-z0-9\s]")


class TokenValidationError(Exception):
    """Base error for rejected JWT access/refresh tokens."""


class TokenExpiredError(TokenValidationError):
    """Raised when a signed JWT has expired."""


def hash_password(password: str) -> str:
    """Hash a validated plaintext password using Argon2id."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password cannot be empty.")
    return _PASSWORD_HASHER.hash(password)


def verify_password(hashed_password: Optional[str], candidate_password: str) -> bool:
    """Constant-time Argon2id password verification (runs dummy verify if no hash is present)."""
    if not isinstance(candidate_password, str) or not candidate_password:
        return False
    target_hash = hashed_password or _DUMMY_ARGON2_HASH
    try:
        matched = _PASSWORD_HASHER.verify(target_hash, candidate_password)
        return bool(hashed_password) and bool(matched)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(hashed_password: str) -> bool:
    return _PASSWORD_HASHER.check_needs_rehash(hashed_password)


def validate_password_strength(
    password: str,
    *,
    email: Optional[str] = None,
    full_name: Optional[str] = None,
) -> None:
    """Enforce strong password policy without logging or echoing raw credentials."""
    if not isinstance(password, str):
        raise ValueError("Password must be a text string.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long.")
    if password.strip() != password:
        raise ValueError("Password cannot start or end with whitespace.")
    if not _UPPER_RE.search(password):
        raise ValueError("Password must include at least one uppercase letter.")
    if not _LOWER_RE.search(password):
        raise ValueError("Password must include at least one lowercase letter.")
    if not _DIGIT_RE.search(password):
        raise ValueError("Password must include at least one numeric digit.")
    if not _SPECIAL_RE.search(password):
        raise ValueError("Password must include at least one special character.")

    lower_pw = password.lower()
    if email and "@" in email:
        local_part = email.split("@", 1)[0].strip().lower()
        if len(local_part) >= 4 and local_part in lower_pw:
            raise ValueError("Password must not contain your email identifier.")
    if full_name:
        for token in full_name.strip().lower().split():
            if len(token) >= 4 and token in lower_pw:
                raise ValueError("Password must not contain parts of your full name.")


def hash_token_digest(raw_token: str) -> str:
    """Compute irreversible SHA-256 hex digest for persisted refresh token storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    """Generate a high-entropy random CSRF token."""
    return secrets.token_urlsafe(32)


def verify_csrf_tokens(cookie_token: Optional[str], header_token: Optional[str]) -> bool:
    """Constant-time double-submit CSRF token comparison."""
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token.strip(), header_token.strip())


def create_access_token(
    *,
    user_id: str,
    email: str,
    role: str,
    full_name: str,
    permissions: Optional[list[str]] = None,
    facility_ids: Optional[list[str]] = None,
    ttl_seconds: Optional[int] = None,
    jti: Optional[str] = None,
) -> Dict[str, Any]:
    """Create signed short-lived JWT access token with unique jti, role, permissions, and facilities."""
    cfg = get_auth_config()
    now = datetime.now(timezone.utc)
    ttl = ttl_seconds if ttl_seconds is not None else cfg.access_token_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)
    token_id = jti or f"acc-{uuid.uuid4().hex}"
    payload = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": user_id,
        "email": email,
        "role": role,
        "permissions": list(permissions or []),
        "facilities": list(facility_ids or []),
        "name": full_name,
        "type": "access",
        "jti": token_id,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    encoded = jwt.encode(payload, cfg.jwt_secret, algorithm=JWT_ALGORITHM)
    return {
        "token": encoded,
        "jti": token_id,
        "expires_at": expires_at,
    }


def create_refresh_token(
    *,
    user_id: str,
    family_id: Optional[str] = None,
    ttl_seconds: Optional[int] = None,
    jti: Optional[str] = None,
) -> Dict[str, Any]:
    """Create signed refresh JWT bound to a rotation family."""
    cfg = get_auth_config()
    now = datetime.now(timezone.utc)
    ttl = ttl_seconds if ttl_seconds is not None else cfg.refresh_token_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)
    token_id = jti or f"ref-{uuid.uuid4().hex}"
    fam = family_id or f"fam-{uuid.uuid4().hex}"
    payload = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": user_id,
        "fam": fam,
        "type": "refresh",
        "jti": token_id,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    encoded = jwt.encode(payload, cfg.jwt_secret, algorithm=JWT_ALGORITHM)
    return {
        "token": encoded,
        "jti": token_id,
        "family_id": fam,
        "expires_at": expires_at,
    }


def decode_jwt_token(token: str, *, expected_type: str) -> Dict[str, Any]:
    """Verify JWT signature, expiration, issuer, audience, and token type."""
    if not token or not isinstance(token, str):
        raise TokenValidationError("Authentication token missing.")
    cfg = get_auth_config()
    try:
        claims = jwt.decode(
            token,
            cfg.jwt_secret,
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["sub", "exp", "iat", "jti", "type", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Authentication session has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenValidationError("Invalid authentication token.") from exc

    if claims.get("type") != expected_type:
        raise TokenValidationError(f"Invalid token type: expected '{expected_type}'.")
    return claims
