"""Служебные операции."""

from __future__ import annotations

from fastapi import APIRouter

from app.schemas.common import HealthResponse

router = APIRouter(tags=["system"])


@router.get(
    "/health",
    response_model=HealthResponse,
    operation_id="healthCheck",
    summary="Проверка живости сервиса",
)
async def health() -> HealthResponse:
    # Эндпоинт объявлен async def, но не делает блокирующих вызовов:
    # ответ формируется в памяти, база и календарь не опрашиваются.
    return HealthResponse(status="ok")
