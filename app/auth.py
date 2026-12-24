from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from pathlib import Path

from fastapi import HTTPException, Request

from .config import Settings
from .db import Database
from .utils import safe_write

log = logging.getLogger("fastai.auth")

PBKDF2_ITERATIONS = 600_000
LOGIN_WINDOW = 300
LOGIN_MAX_ATTEMPTS = 8
_attempts: dict[str, list[float]] = {}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algorithm, iterations, salt_b64, digest_b64 = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        salt = _unb64(salt_b64)
        expected = _unb64(digest_b64)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt, int(iterations)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def ensure_admin(db: Database, settings: Settings) -> str | None:
    """Ensure an admin password hash exists.

    Returns the plain-text initial password only on first creation, so the
    caller (or the installer) can show it once.
    """
    existing = db.get_setting("admin_password_hash")
    if existing:
        return None
    initial = settings.initial_password_hash
    generated: str | None = None
    if initial and initial.startswith("pbkdf2_sha256$"):
        password_hash = initial
    else:
        generated = secrets.token_urlsafe(12)
        password_hash = hash_password(generated)
    db.set_setting("admin_password_hash", password_hash)
    db.set_setting("admin_username", settings.admin_user)
    if generated:
        target = settings.data_dir / "initial_admin_password.txt"
        safe_write(
            target,
            "FastAI 初始管理员密码（登录后请立即修改）\n"
            f"用户名: {settings.admin_user}\n密码: {generated}\n",
            0o600,
        )
        log.warning("Generated initial admin password: %s", generated)
        log.warning("It is also stored in %s", target)
    return generated


def set_admin_password(db: Database, password: str) -> None:
    db.set_setting("admin_password_hash", hash_password(password))


def get_admin_username(db: Database, settings: Settings) -> str:
    return db.get_setting("admin_username", settings.admin_user) or settings.admin_user


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(24)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, token: str | None) -> None:
    expected = request.session.get("csrf")
    if not expected or not token or not secrets.compare_digest(expected, token):
        raise HTTPException(status_code=403, detail="CSRF 校验失败，请刷新页面重试")


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def login_allowed(ip: str) -> bool:
    now = time.time()
    attempts = [stamp for stamp in _attempts.get(ip, []) if now - stamp < LOGIN_WINDOW]
    _attempts[ip] = attempts
    return len(attempts) < LOGIN_MAX_ATTEMPTS


def record_login_failure(ip: str) -> None:
    now = time.time()
    attempts = [stamp for stamp in _attempts.get(ip, []) if now - stamp < LOGIN_WINDOW]
    attempts.append(now)
    _attempts[ip] = attempts


def clear_login_failures(ip: str) -> None:
    _attempts.pop(ip, None)


def is_logged_in(request: Request) -> bool:
    return bool(request.session.get("admin"))


def require_api(request: Request) -> None:
    if not is_logged_in(request):
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")


def require_page(request: Request) -> None:
    if not is_logged_in(request):
        raise HTTPException(status_code=307, headers={"Location": "/login"})
