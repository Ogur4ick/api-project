"""Аутентификация: выпуск токена по логину и паролю."""

from __future__ import annotations

from app.config import Settings
from app.db.session import UnitOfWork
from app.errors import InvalidCredentials
from app.security import create_access_token, verify_password


class AuthService:
    def __init__(self, uow: UnitOfWork, settings: Settings) -> None:
        self._uow = uow
        self._settings = settings

    async def issue_token(self, *, username: str, password: str) -> str:
        user = await self._uow.users.get_by_username(username)
        # Одинаковый ответ на «нет пользователя» и «неверный пароль»:
        # иначе по коду можно перебирать логины.
        if user is None or not user.is_active:
            raise InvalidCredentials()
        if not verify_password(password, user.password_hash):
            raise InvalidCredentials()

        token, _ = create_access_token(
            subject=str(user.id),
            role=user.role,
            secret=self._settings.jwt_secret,
            algorithm=self._settings.jwt_algorithm,
            ttl_minutes=self._settings.jwt_ttl_minutes,
        )
        return token
