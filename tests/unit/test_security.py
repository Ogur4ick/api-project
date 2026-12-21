"""Пароли и токены."""

from __future__ import annotations

import pytest

from app.errors import Unauthorized
from app.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

SECRET = "unit-test-secret-with-enough-entropy-32"


def test_hash_is_salted_and_verifiable():
    first = hash_password("alice-secret")
    second = hash_password("alice-secret")
    assert first != second, "соль должна быть случайной"
    assert verify_password("alice-secret", first)
    assert not verify_password("alice-secrets", first)


def test_broken_hash_does_not_raise():
    assert verify_password("whatever", "not-a-valid-hash") is False
    assert verify_password("whatever", "sha1$1$00$00") is False


def test_token_roundtrip():
    token, ttl = create_access_token(
        subject="7", role="employee", secret=SECRET, algorithm="HS256", ttl_minutes=5
    )
    claims = decode_access_token(token=token, secret=SECRET, algorithm="HS256")
    assert claims["sub"] == "7"
    assert claims["role"] == "employee"
    assert ttl == 300


def test_token_with_wrong_secret_is_rejected():
    token, _ = create_access_token(
        subject="7",
        role="employee",
        secret="another-secret-with-enough-entropy",
        algorithm="HS256",
        ttl_minutes=5,
    )
    with pytest.raises(Unauthorized):
        decode_access_token(token=token, secret=SECRET, algorithm="HS256")


def test_expired_token_is_rejected():
    token, _ = create_access_token(
        subject="7", role="employee", secret=SECRET, algorithm="HS256", ttl_minutes=-1
    )
    with pytest.raises(Unauthorized):
        decode_access_token(token=token, secret=SECRET, algorithm="HS256")
