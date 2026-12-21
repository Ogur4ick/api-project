"""Брони: создание, чтение, смена статуса."""

from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status

from app.clients.calendar import ProductionCalendar
from app.config import Settings
from app.db.session import UnitOfWork, get_uow
from app.deps import get_app_settings, get_calendar, get_current_user
from app.errors import ValidationFailed, detail
from app.models.user import User
from app.schemas.bookings import (
    BookingListResponse,
    BookingResponse,
    CreateBookingRequest,
)
from app.schemas.common import ErrorResponse
from app.services.bookings import BookingService, to_response, to_responses

router = APIRouter(tags=["bookings"], prefix="/bookings")


def _service(uow: UnitOfWork, calendar: ProductionCalendar, settings: Settings) -> BookingService:
    return BookingService(uow, calendar, settings)


def _parse_key(raw: str) -> UUID:
    """Разбор Idempotency-Key — транспортная деталь, не правило домена."""
    try:
        return UUID(raw)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValidationFailed(
            "Некорректный Idempotency-Key",
            details=[detail("Idempotency-Key", "format", "Ожидается UUID")],
        ) from exc


@router.post(
    "",
    response_model=BookingResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="createBooking",
    summary="Создать бронь",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
async def create_booking(
    payload: CreateBookingRequest,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> BookingResponse:
    booking, _replay = await _service(uow, calendar, settings).create(
        user=user, payload=payload, idempotency_key=_parse_key(idempotency_key)
    )
    response.headers["Location"] = f"/api/v1/bookings/{booking.id}"
    return to_response(booking)


@router.get(
    "",
    response_model=BookingListResponse,
    operation_id="listBookings",
    summary="Список броней",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
    },
)
async def list_bookings(
    resource_id: int | None = Query(default=None, ge=1),
    status_filter: Literal["pending", "confirmed", "cancelled"] | None = Query(
        default=None, alias="status"
    ),
    from_dt: dt.datetime | None = Query(default=None, alias="from"),
    to_dt: dt.datetime | None = Query(default=None, alias="to"),
    sort: str = Query(default="starts_at"),
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> BookingListResponse:
    rows, pagination = await _service(uow, calendar, settings).list(
        user=user,
        resource_id=resource_id,
        status=status_filter,
        from_dt=from_dt,
        to_dt=to_dt,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return BookingListResponse(data=to_responses(rows), pagination=pagination)


@router.get(
    "/{booking_id}",
    response_model=BookingResponse,
    operation_id="getBooking",
    summary="Получить бронь",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def get_booking(
    booking_id: int,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> BookingResponse:
    booking = await _service(uow, calendar, settings).get(user=user, booking_id=booking_id)
    return to_response(booking)


@router.post(
    "/{booking_id}/confirm",
    response_model=BookingResponse,
    operation_id="confirmBooking",
    summary="Подтвердить бронь",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
async def confirm_booking(
    booking_id: int,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> BookingResponse:
    booking = await _service(uow, calendar, settings).confirm(user=user, booking_id=booking_id)
    return to_response(booking)


@router.post(
    "/{booking_id}/cancel",
    response_model=BookingResponse,
    operation_id="cancelBooking",
    summary="Отменить бронь",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
async def cancel_booking(
    booking_id: int,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> BookingResponse:
    booking = await _service(uow, calendar, settings).cancel(user=user, booking_id=booking_id)
    return to_response(booking)
