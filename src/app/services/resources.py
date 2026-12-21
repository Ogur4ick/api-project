"""Сценарии переговорных: список, создание, карточка, свободные интервалы."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from app.clients.calendar import ProductionCalendar
from app.config import Settings
from app.db.session import UnitOfWork
from app.domain.intervals import free_gaps
from app.errors import Forbidden, NotFound
from app.models.resource import Resource
from app.models.user import User
from app.schemas.common import Pagination
from app.schemas.resources import (
    AvailabilityResponse,
    AvailabilitySlot,
    CreateResourceRequest,
    ResourceListResponse,
    ResourceResponse,
)


class ResourceService:
    def __init__(self, uow: UnitOfWork, calendar: ProductionCalendar, settings: Settings) -> None:
        self._uow = uow
        self._calendar = calendar
        self._settings = settings

    def _page_size(self, limit: int | None) -> int:
        """limit больше максимума приводится к максимуму, а не роняет запрос."""
        value = self._settings.default_page_size if limit is None else limit
        return max(1, min(value, self._settings.max_page_size))

    async def list(
        self, *, is_active: bool | None, limit: int | None, offset: int
    ) -> ResourceListResponse:
        page_size = self._page_size(limit)
        rows, total = await self._uow.resources.list(
            is_active=is_active, limit=page_size, offset=offset
        )
        return ResourceListResponse(
            data=[ResourceResponse.model_validate(row) for row in rows],
            pagination=Pagination(
                total=total,
                limit=page_size,
                offset=offset,
                has_more=offset + len(rows) < total,
            ),
        )

    async def create(self, *, user: User, payload: CreateResourceRequest) -> Resource:
        if not user.is_admin:
            raise Forbidden("Создавать переговорные может только администратор")
        resource = Resource(
            name=payload.name, capacity=payload.capacity, is_active=payload.is_active
        )
        return await self._uow.resources.add(resource)

    async def get(self, resource_id: int) -> Resource:
        resource = await self._uow.resources.get(resource_id)
        if resource is None:
            raise NotFound("Переговорная не найдена")
        return resource

    async def availability(self, *, resource_id: int, day: date) -> AvailabilityResponse:
        resource = await self.get(resource_id)

        zone = self._settings.timezone
        day_start_local = datetime.combine(day, time.min, tzinfo=zone)
        day_end_local = day_start_local + timedelta(days=1)
        day_start = day_start_local.astimezone(timezone.utc)
        day_end = day_end_local.astimezone(timezone.utc)

        busy = await self._uow.bookings.busy_intervals(
            resource_id=resource.id, window_start=day_start, window_end=day_end
        )
        gaps = free_gaps(day_start, day_end, [(b[0], b[1]) for b in busy])

        return AvailabilityResponse(
            resource_id=resource.id,
            date=day,
            slots=[AvailabilitySlot(starts_at=left, ends_at=right) for left, right in gaps],
        )
