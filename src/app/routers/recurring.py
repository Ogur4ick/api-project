"""Повторяющиеся брони: создание серии, список, карточка, отмена серии."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.clients.calendar import ProductionCalendar
from app.config import Settings
from app.db.session import UnitOfWork, get_uow
from app.deps import get_app_settings, get_calendar, get_current_user
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.recurring import (
    CreateRecurringBookingRequest,
    RecurringBookingDetail,
    RecurringBookingList,
)
from app.services.recurring import RecurringService

router = APIRouter(tags=["recurring"], prefix="/recurring-bookings")


def _service(uow: UnitOfWork, calendar: ProductionCalendar, settings: Settings) -> RecurringService:
    return RecurringService(uow, calendar, settings)


@router.post(
    "",
    response_model=RecurringBookingDetail,
    status_code=status.HTTP_201_CREATED,
    operation_id="createRecurringBooking",
    summary="Создать серию повторяющихся броней",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def create_recurring_booking(
    payload: CreateRecurringBookingRequest,
    response: Response,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> RecurringBookingDetail:
    service = _service(uow, calendar, settings)
    series = await service.create(user=user, payload=payload)
    response.headers["Location"] = f"/api/v1/recurring-bookings/{series.id}"
    return await service.detail(user=user, series_id=series.id)


@router.get(
    "",
    response_model=RecurringBookingList,
    operation_id="listRecurringBookings",
    summary="Список серий",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
    },
)
async def list_recurring_bookings(
    resource_id: int | None = Query(default=None, ge=1),
    status_filter: Literal["active", "cancelled"] | None = Query(default=None, alias="status"),
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> RecurringBookingList:
    data, pagination = await _service(uow, calendar, settings).list(
        user=user,
        resource_id=resource_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return RecurringBookingList(data=data, pagination=pagination)


@router.get(
    "/{series_id}",
    response_model=RecurringBookingDetail,
    operation_id="getRecurringBooking",
    summary="Получить серию",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def get_recurring_booking(
    series_id: int,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> RecurringBookingDetail:
    return await _service(uow, calendar, settings).detail(user=user, series_id=series_id)


@router.post(
    "/{series_id}/cancel",
    response_model=RecurringBookingDetail,
    operation_id="cancelRecurringBooking",
    summary="Отменить серию",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
async def cancel_recurring_booking(
    series_id: int,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> RecurringBookingDetail:
    return await _service(uow, calendar, settings).cancel(user=user, series_id=series_id)


__all__ = ["router"]
