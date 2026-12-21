"""Получение токена доступа."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.config import Settings
from app.db.session import UnitOfWork, get_uow
from app.deps import get_app_settings
from app.schemas.auth import TokenRequest, TokenResponse
from app.schemas.common import ErrorResponse
from app.services.auth import AuthService

router = APIRouter(tags=["auth"])


@router.post(
    "/auth/token",
    response_model=TokenResponse,
    operation_id="issueToken",
    summary="Получить токен доступа",
    responses={401: {"model": ErrorResponse}},
)
async def issue_token(
    payload: TokenRequest,
    uow: UnitOfWork = Depends(get_uow),
    settings: Settings = Depends(get_app_settings),
) -> TokenResponse:
    service = AuthService(uow, settings)
    token = await service.issue_token(username=payload.username, password=payload.password)
    return TokenResponse(access_token=token, token_type="bearer")
