"""Зависимости FastAPI: настройки, единица работы, календарь, текущий пользователь."""

from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.clients.calendar import ProductionCalendar
from app.config import Settings, get_settings
from app.db.session import UnitOfWork, get_uow
from app.errors import Unauthorized
from app.models.user import User
from app.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


def get_app_settings() -> Settings:
    return get_settings()


def get_calendar(request: Request) -> ProductionCalendar:
    """Клиент календаря создаётся один раз при старте приложения."""
    return request.app.state.calendar


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    uow: UnitOfWork = Depends(get_uow),
    settings: Settings = Depends(get_app_settings),
) -> User:
    if credentials is None or not credentials.credentials:
        raise Unauthorized("Требуется токен доступа")

    claims = decode_access_token(
        token=credentials.credentials,
        secret=settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    try:
        user_id = int(claims["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise Unauthorized("Некорректный токен") from exc

    user = await uow.users.get_by_id(user_id)
    if user is None or not user.is_active:
        raise Unauthorized("Пользователь не найден или отключён")

    request.state.user_id = user.id
    return user
