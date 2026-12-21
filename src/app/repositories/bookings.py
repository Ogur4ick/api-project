"""Репозиторий броней.

Запросы параметризованы; пересечение намеренно считается на стороне БД
(условие starts_at < :end AND ends_at > :start), чтобы не тянуть строки в Python.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.booking import Booking, BookingStatus


class BookingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, booking: Booking) -> Booking:
        self._session.add(booking)
        await self._session.flush()
        return booking

    async def get(self, booking_id: int) -> Booking | None:
        return await self._session.get(Booking, booking_id)

    async def lock(self, booking_id: int) -> Booking | None:
        result = await self._session.execute(
            select(Booking).where(Booking.id == booking_id).with_for_update()
        )
        return result.scalar_one_or_none()

    async def count_active_for_user(self, user_id: int) -> int:
        return int(
            await self._session.scalar(
                select(func.count())
                .select_from(Booking)
                .where(
                    Booking.user_id == user_id,
                    Booking.status.in_(BookingStatus.active()),
                    # Завершившиеся брони лимит не занимают: иначе сотрудник
                    # навсегда упирается в потолок после пяти встреч.
                    Booking.ends_at > func.now(),
                )
            )
            or 0
        )

    async def overlapping(
        self,
        *,
        resource_id: int,
        starts_at: datetime,
        ends_at: datetime,
        exclude_booking_id: int | None = None,
    ) -> Sequence[Booking]:
        stmt = select(Booking).where(
            Booking.resource_id == resource_id,
            Booking.status.in_(BookingStatus.active()),
            Booking.starts_at < ends_at,
            Booking.ends_at > starts_at,
        )
        if exclude_booking_id is not None:
            stmt = stmt.where(Booking.id != exclude_booking_id)
        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def busy_intervals(
        self, *, resource_id: int, window_start: datetime, window_end: datetime
    ) -> Sequence[tuple[datetime, datetime]]:
        result = await self._session.execute(
            select(Booking.starts_at, Booking.ends_at).where(
                Booking.resource_id == resource_id,
                Booking.status.in_(BookingStatus.active()),
                Booking.starts_at < window_end,
                Booking.ends_at > window_start,
            )
        )
        return [(row[0], row[1]) for row in result.all()]

    def _list_filters(
        self,
        *,
        user_id: int | None,
        resource_id: int | None,
        status: str | None,
        from_dt: datetime | None,
        to_dt: datetime | None,
    ) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = []
        if user_id is not None:
            filters.append(Booking.user_id == user_id)
        if resource_id is not None:
            filters.append(Booking.resource_id == resource_id)
        if status is not None:
            filters.append(Booking.status == status)
        if from_dt is not None:
            filters.append(Booking.starts_at >= from_dt)
        if to_dt is not None:
            filters.append(Booking.starts_at < to_dt)
        return filters

    async def list(
        self,
        *,
        user_id: int | None,
        resource_id: int | None,
        status: str | None,
        from_dt: datetime | None,
        to_dt: datetime | None,
        order_by: ColumnElement,
        limit: int,
        offset: int,
    ) -> tuple[list[Booking], int]:
        filters = self._list_filters(
            user_id=user_id,
            resource_id=resource_id,
            status=status,
            from_dt=from_dt,
            to_dt=to_dt,
        )
        total = await self._session.scalar(
            select(func.count()).select_from(Booking).where(*filters)
        )
        result = await self._session.execute(
            select(Booking)
            .where(*filters)
            .order_by(order_by, Booking.id)
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def expire_pending(self, *, created_before: datetime, limit: int) -> Sequence[Booking]:
        """Отменяет просроченные неподтверждённые брони и возвращает их список.

        SKIP LOCKED позволяет нескольким репликам разбирать очередь без
        взаимных блокировок: каждая бронь достаётся ровно одному воркеру.
        """
        result = await self._session.execute(
            select(Booking)
            .where(
                Booking.status == BookingStatus.PENDING.value,
                Booking.created_at < created_before,
            )
            .order_by(Booking.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        expired = list(result.scalars().all())
        for booking in expired:
            booking.status = BookingStatus.CANCELLED.value
        return expired

    async def stats_for_user(self, user_id: int) -> Mapping[str, int]:
        result = await self._session.execute(
            select(Booking.status, func.count())
            .where(Booking.user_id == user_id)
            .group_by(Booking.status)
        )
        return {status: int(count) for status, count in result.all()}


SORT_COLUMNS = {
    "starts_at": Booking.starts_at,
    "created_at": Booking.created_at,
}


def order_expression(field: str, descending: bool) -> ColumnElement:
    """Колонка сортировки по имени из запроса. Неизвестное поле -> KeyError."""
    column = SORT_COLUMNS[field]
    return column.desc() if descending else column.asc()
