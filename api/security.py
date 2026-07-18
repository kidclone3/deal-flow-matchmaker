"""Session-based authentication for the founder portal.

Sessions are opaque random tokens. Only their SHA-256 digests are stored in
Postgres; the browser receives an HttpOnly session cookie and a readable CSRF
cookie that must be echoed in ``X-CSRF-Token`` for mutations.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response

from spine import config

_PASSWORDS = PasswordHasher()
_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


@dataclass(frozen=True)
class AuthUser:
    id: uuid.UUID
    email: str
    role: str


def normalize_email(value: str) -> str:
    email = value.strip().lower()
    if len(email) > 254 or not _EMAIL.fullmatch(email):
        raise HTTPException(422, "email không hợp lệ")
    return email


def validate_password(value: str) -> str:
    if len(value) < 8 or len(value) > 128:
        raise HTTPException(422, "mật khẩu phải có từ 8 đến 128 ký tự")
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise HTTPException(422, "mật khẩu cần có ít nhất một chữ và một số")
    return value


async def hash_password(value: str) -> str:
    return await asyncio.to_thread(_PASSWORDS.hash, validate_password(value))


async def verify_password(password_hash: str, value: str) -> bool:
    try:
        return await asyncio.to_thread(_PASSWORDS.verify, password_hash, value)
    except VerifyMismatchError:
        return False


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


async def start_session(pool, response: Response, user_id: uuid.UUID) -> str:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    expires = datetime.now(timezone.utc) + timedelta(hours=config.SESSION_TTL_HOURS)
    await pool.execute(
        "INSERT INTO sessions (token_hash, user_id, csrf_token_hash, expires_at) "
        "VALUES ($1,$2,$3,$4)",
        _digest(token), user_id, _digest(csrf), expires,
    )
    max_age = config.SESSION_TTL_HOURS * 3600
    response.set_cookie(
        config.SESSION_COOKIE, token, httponly=True, secure=config.COOKIE_SECURE,
        samesite="lax", max_age=max_age, path="/",
    )
    response.set_cookie(
        config.CSRF_COOKIE, csrf, httponly=False, secure=config.COOKIE_SECURE,
        samesite="lax", max_age=max_age, path="/",
    )
    return csrf


async def end_session(pool, request: Request, response: Response) -> None:
    token = request.cookies.get(config.SESSION_COOKIE)
    if token:
        await pool.execute("DELETE FROM sessions WHERE token_hash=$1", _digest(token))
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    response.delete_cookie(config.CSRF_COOKIE, path="/")


async def current_user(request: Request) -> AuthUser:
    token = request.cookies.get(config.SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "cần đăng nhập")
    row = await request.app.state.store.pool.fetchrow(
        "SELECT u.id, u.email, u.role, s.csrf_token_hash "
        "FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=$1 AND s.expires_at > now()",
        _digest(token),
    )
    if row is None:
        raise HTTPException(401, "phiên đăng nhập đã hết hạn")
    request.state.csrf_token_hash = row["csrf_token_hash"]
    return AuthUser(id=row["id"], email=row["email"], role=row["role"])


async def require_founder(user: AuthUser = Depends(current_user)) -> AuthUser:
    if user.role != "founder":
        raise HTTPException(403, "chỉ founder được truy cập")
    return user


async def require_operator(user: AuthUser = Depends(current_user)) -> AuthUser:
    if user.role != "nic_operator":
        raise HTTPException(403, "chỉ NIC operator được truy cập")
    return user


async def require_csrf(request: Request, user: AuthUser = Depends(current_user)) -> AuthUser:
    supplied = request.headers.get("X-CSRF-Token", "")
    expected = getattr(request.state, "csrf_token_hash", "")
    if not supplied or not hmac.compare_digest(_digest(supplied), expected):
        raise HTTPException(403, "CSRF token không hợp lệ")
    return user
