"""Репозиторий серий: только SQL, без бизнес-правил.

Пересечения по времени считаются в PostgreSQL: сервис получает занятые
интервалы окна одной выборкой и сравнивает их в Python, потому что вхождения
серии — это набор известных заранее интервалов, а не один диапазон.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.booking import Booking, BookingStatus
from app.models.recurring import (
    BookingSeries,
    BookingSeriesOccurrence,
    SeriesStatus,
)


class RecurringRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_series(self, series: BookingSeries) -> BookingSeries:
        self._session.add(series)
        await self._session.flush()
        return series

    async def add_occurrence(self, occurrence: BookingSeriesOccurrence) -> None:
        self._session.add(occurrence)

    async def get(self, series_id: int) -> BookingSeries | None:
        return await self._session.get(BookingSeries, series_id)

    async def lock(self, series_id: int) -> BookingSeries | None:
        """FOR UPDATE: две одновременные отмены не разойдутся в статусах."""
        result = await self._session.execute(
            select(BookingSeries).where(BookingSeries.id == series_id).with_for_update()
        )
        return result.scalar_one_or_none()

    async def find_active_duplicate(
        self,
        *,
        user_id: int,
        resource_id: int,
        weekday: int,
        local_start_time: time,
        frequency: str,
        valid_from: date,
        valid_until: date,
    ) -> BookingSeries | None:
        """Активная серия того же сотрудника с тем же расписанием и общим периодом."""
        result = await self._session.execute(
            select(BookingSeries).where(
                BookingSeries.user_id == user_id,
                BookingSeries.resource_id == resource_id,
                BookingSeries.weekday == weekday,
                BookingSeries.local_start_time == local_start_time,
                BookingSeries.frequency == frequency,
                BookingSeries.status == SeriesStatus.ACTIVE.value,
                BookingSeries.valid_from <= valid_until,
                BookingSeries.valid_until >= valid_from,
            )
        )
        return result.scalars().first()

    def _filters(
        self, *, user_id: int | None, resource_id: int | None, status: str | None
    ) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if user_id is not None:
            filters.append(BookingSeries.user_id == user_id)
        if resource_id is not None:
            filters.append(BookingSeries.resource_id == resource_id)
        if status is not None:
            filters.append(BookingSeries.status == status)
        return filters

    async def list(
        self,
        *,
        user_id: int | None,
        resource_id: int | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[BookingSeries], int]:
        filters = self._filters(user_id=user_id, resource_id=resource_id, status=status)
        total = await self._session.scalar(
            select(func.count()).select_from(BookingSeries).where(*filters)
        )
        result = await self._session.execute(
            select(BookingSeries)
            .where(*filters)
            .order_by(BookingSeries.created_at.desc(), BookingSeries.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def occurrences(
        self, series_id: int
    ) -> Sequence[tuple[BookingSeriesOccurrence, Booking]]:
        """Вхождения серии вместе с их бронями, по возрастанию даты."""
        result = await self._session.execute(
            select(BookingSeriesOccurrence, Booking)
            .join(Booking, Booking.id == BookingSeriesOccurrence.booking_id)
            .where(BookingSeriesOccurrence.series_id == series_id)
            .order_by(BookingSeriesOccurrence.occurs_on)
        )
        return [(row[0], row[1]) for row in result.all()]

    async def count_occurrences(self, series_id: int) -> int:
        return int(
            await self._session.scalar(
                select(func.count())
                .select_from(BookingSeriesOccurrence)
                .where(BookingSeriesOccurrence.series_id == series_id)
            )
            or 0
        )

    async def busy_in_window(
        self, *, resource_id: int, window_start: datetime, window_end: datetime
    ) -> Sequence[tuple[datetime, datetime]]:
        """Занятые интервалы переговорки в окне серии — одной выборкой."""
        result = await self._session.execute(
            select(Booking.starts_at, Booking.ends_at).where(
                Booking.resource_id == resource_id,
                Booking.status != BookingStatus.CANCELLED.value,
                Booking.starts_at < window_end,
                Booking.ends_at > window_start,
            )
        )
        return [(row[0], row[1]) for row in result.all()]

    async def count_occurrences_by_series(self, series_ids: Sequence[int]) -> dict[int, int]:
        """Число вхождений для страницы списка — одним запросом, без N+1."""
        if not series_ids:
            return {}
        result = await self._session.execute(
            select(BookingSeriesOccurrence.series_id, func.count())
            .where(BookingSeriesOccurrence.series_id.in_(series_ids))
            .group_by(BookingSeriesOccurrence.series_id)
        )
        return {series_id: int(count) for series_id, count in result.all()}
