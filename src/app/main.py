"""Точка входа: сборка приложения, обработчики ошибок, фоновая задача.

Здесь единственное место, где доменные исключения превращаются в HTTP-ответы,
и единственное место, где создаётся httpx.AsyncClient.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.clients.calendar import ProductionCalendar
from app.clients.http import build_http_client
from app.config import Settings, get_settings
from app.db.session import UnitOfWork, dispose_engine, init_engine, session_scope
from app.errors import DomainError
from app.routers import auth, bookings, recurring, resources, system
from app.services.bookings import BookingService

logger = logging.getLogger("app")

API_PREFIX = "/api/v1"

# Описания тегов: те же, что в openapi.yaml, поэтому Swagger группирует операции
# так же, как контракт.
TAGS_METADATA = [
    {"name": "system", "description": "Служебные операции"},
    {"name": "auth", "description": "Получение токена"},
    {"name": "resources", "description": "Переговорки"},
    {"name": "bookings", "description": "Брони"},
    {
        "name": "recurring",
        "description": "Повторяющиеся брони — серия встреч по расписанию",
    },
]


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:8]}")


def _error_payload(
    request: Request,
    *,
    code: str,
    message: str,
    details: list[dict] | None = None,
) -> dict:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or [],
            "request_id": _request_id(request),
        }
    }


def _validation_details(errors: list[dict]) -> list[dict]:
    """Перевод ошибок pydantic в формат ErrorDetail: field/issue/message."""
    details: list[dict] = []
    for error in errors:
        location = [part for part in error.get("loc", ()) if part != "body"]
        field = ".".join(str(part) for part in location)
        if error.get("type") == "json_invalid":
            field = ""
        details.append(
            {
                "field": field,
                "issue": str(error.get("type", "invalid")),
                "message": str(error.get("msg", "Некорректное значение")),
            }
        )
    return details


async def _expiry_worker(app: FastAPI, stop: asyncio.Event) -> None:
    """Отменяет просроченные неподтверждённые брони.

    Своя сессия и своя транзакция на каждый проход — фоновая задача не делит
    состояние с HTTP-запросами.
    """
    settings: Settings = app.state.settings
    while not stop.is_set():
        try:
            async with session_scope() as session:
                service = BookingService(UnitOfWork(session), app.state.calendar, settings)
                expired = await service.expire_pending()
                if expired:
                    logger.info("Отменено просроченных броней: %s", expired)
        except asyncio.CancelledError:
            raise
        except Exception:  # фоновая задача не должна умирать из-за одного сбоя
            logger.exception("Сбой в фоновой задаче отмены просроченных броней")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.expiry_sweep_interval_seconds)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    init_engine(settings)

    http_client = build_http_client(settings)
    app.state.http_client = http_client
    app.state.calendar = ProductionCalendar(http_client, settings)

    stop = asyncio.Event()
    worker = asyncio.create_task(_expiry_worker(app, stop), name="expiry-worker")
    app.state.expiry_stop = stop
    app.state.expiry_worker = worker
    try:
        yield
    finally:
        stop.set()
        worker.cancel()
        try:
            await worker
        except (asyncio.CancelledError, Exception):
            logger.debug("Фоновая задача остановлена")
        await app.state.http_client.aclose()
        await dispose_engine()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(
        title="Meeting Room Booking API",
        version="1.0.0",
        description=(
            "Сервис бронирования переговорных. Ядро контракта и расширение "
            "«Повторяющиеся брони»: серия встреч по недельному расписанию."
        ),
        lifespan=lifespan,
        openapi_tags=TAGS_METADATA,
    )
    app.state.settings = settings or get_settings()

    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        request.state.request_id = (
            request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:8]}"
        )
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError):
        return JSONResponse(
            status_code=exc.http_status,
            content=_error_payload(
                request, code=exc.code, message=exc.message, details=exc.details
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content=_error_payload(
                request,
                code="VALIDATION_ERROR",
                message="Некорректные данные запроса",
                details=_validation_details(exc.errors()),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        code = {404: "NOT_FOUND", 401: "UNAUTHORIZED", 403: "FORBIDDEN"}.get(
            exc.status_code, "INVALID_REQUEST"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(request, code=code, message=str(exc.detail)),
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        # Наружу — только стабильный код: SQL, имена таблиц и трассировка
        # остаются в логах.
        logger.exception("Необработанная ошибка")
        return JSONResponse(
            status_code=500,
            content=_error_payload(
                request, code="INTERNAL_ERROR", message="Внутренняя ошибка сервиса"
            ),
        )

    for module in (system, auth, resources, bookings, recurring):
        app.include_router(module.router, prefix=API_PREFIX)

    return app


app = create_app()
