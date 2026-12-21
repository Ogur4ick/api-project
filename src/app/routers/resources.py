"""Переговорные: список, создание, карточка, доступность."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Query, Response, status

from app.clients.calendar import ProductionCalendar
from app.config import Settings
from app.db.session import UnitOfWork, get_uow
from app.deps import get_app_settings, get_calendar, get_current_user
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.resources import (
    AvailabilityResponse,
    CreateResourceRequest,
    ResourceListResponse,
    ResourceResponse,
)
from app.services.resources import ResourceService

router = APIRouter(tags=["resources"], prefix="/resources")


def _service(uow: UnitOfWork, calendar: ProductionCalendar, settings: Settings) -> ResourceService:
    return ResourceService(uow, calendar, settings)


@router.get(
    "",
    response_model=ResourceListResponse,
    operation_id="listResources",
    summary="Список переговорок",
    responses={401: {"model": ErrorResponse}},
)
async def list_resources(
    is_active: bool | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> ResourceListResponse:
    return await _service(uow, calendar, settings).list(
        is_active=is_active, limit=limit, offset=offset
    )


@router.post(
    "",
    response_model=ResourceResponse,
    status_code=status.HTTP_201_CREATED,
    operation_id="createResource",
    summary="Создать переговорку",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def create_resource(
    payload: CreateResourceRequest,
    response: Response,
    user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> ResourceResponse:
    resource = await _service(uow, calendar, settings).create(user=user, payload=payload)
    response.headers["Location"] = f"/api/v1/resources/{resource.id}"
    return ResourceResponse.model_validate(resource)


@router.get(
    "/{resource_id}",
    response_model=ResourceResponse,
    operation_id="getResource",
    summary="Получить переговорку",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_resource(
    resource_id: int,
    _user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> ResourceResponse:
    resource = await _service(uow, calendar, settings).get(resource_id)
    return ResourceResponse.model_validate(resource)


@router.get(
    "/{resource_id}/availability",
    response_model=AvailabilityResponse,
    operation_id="getResourceAvailability",
    summary="Свободные интервалы переговорки на дату",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_resource_availability(
    resource_id: int,
    date: dt.date = Query(..., description="Дата в формате YYYY-MM-DD"),
    _user: User = Depends(get_current_user),
    uow: UnitOfWork = Depends(get_uow),
    calendar: ProductionCalendar = Depends(get_calendar),
    settings: Settings = Depends(get_app_settings),
) -> AvailabilityResponse:
    return await _service(uow, calendar, settings).availability(resource_id=resource_id, day=date)
