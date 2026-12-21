"""Пароли и токены доступа.

Пароли хранятся как PBKDF2-HMAC-SHA256 (стандартная библиотека, без нативных
сборок). Токен — JWT HS256, в нём только идентификатор и роль пользователя.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt

from app.errors import Unauthorized

PBKDF2_ITERATIONS = 120_000
PBKDF2_PREFIX = "pbkdf2_sha256"
_SALT_BYTES = 16


def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Возвращает строку `pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>`."""
    salt = os.urandom(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "$".join((PBKDF2_PREFIX, str(iterations), salt.hex(), digest.hex()))


def verify_password(password: str, stored: str) -> bool:
    """Сравнение в постоянном времени, без исключений на битом хеше."""
    try:
        prefix, iterations_raw, salt_hex, digest_hex = stored.split("$")
        if prefix != PBKDF2_PREFIX:
            return False
        expected = bytes.fromhex(digest_hex)
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            int(iterations_raw),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def create_access_token(
    *,
    subject: str,
    role: str,
    secret: str,
    algorithm: str,
    ttl_minutes: int,
) -> tuple[str, int]:
    """Выпускает токен и возвращает его вместе со сроком жизни в секундах."""
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=ttl_minutes)
    payload = {
        "sub": subject,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=algorithm)
    if isinstance(token, bytes):  # PyJWT < 2.0
        token = token.decode("ascii")
    return token, ttl_minutes * 60


def decode_access_token(*, token: str, secret: str, algorithm: str) -> dict:
    """Проверяет подпись и срок действия. Любая проблема -> Unauthorized."""
    try:
        return jwt.decode(
            token,
            secret,
            algorithms=[algorithm],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise Unauthorized("Токен отсутствует или недействителен") from exc


def basic_token_hash(value: str) -> str:
    """Утилита для отпечатков, не связанных с паролями (например, ключей)."""
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).decode()
