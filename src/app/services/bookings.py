"""Сценарии бронирования.

Одна операция — одна транзакция (её открывает зависимость get_uow). Порядок
шагов внутри create важен: сначала идемпотентность, потом внешний календарь
(сетевой вызов, не держим на нём блокировок), потом блокировка пользователя,
проверки и вставка. Пересечение дополнительно гарантировано ограничением БД:
даже если проверка в сервисе пропустит гонку, INSERT упадёт на exclusion
constraint, и клиент получит 409 SLOT_TAKEN.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.clients.calendar import ProductionCalendar
from app.config import Settings
from app.db.constraints import is_overlap_violation
from app.db.session import UnitOfWork
from app.errors import (
    BookingLimitReached,
    Conflict,
    Forbidden,
    IdempotencyMismatch,
    InvalidRequest,
    InvalidState,
    NonWorkingDay,
    NotFound,
    ResourceInactive,
    SlotTaken,
    detail,
)
from app.models.booking import Booking, BookingStatus
from app.models.user import User
from app.repositories.bookings import order_expression
from app.schemas.bookings import BookingResponse, CreateBookingRequest
from app.schemas.common import Pagination

SORT_FIELDS = ("starts_at", "created_at")


def _fingerprint(payload: CreateBookingRequest) -> str:
    """Отпечаток тела: по нему отличаем повтор от противоречия самому себе."""
    canonical = json.dumps(
        {
            "resource_id": payload.resource_id,
            "starts_at": payload.starts_at.astimezone(timezone.utc).isoformat(),
            "ends_at": payload.ends_at.astimezone(timezone.utc).isoformat(),
            "comment": payload.comment,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class BookingService:
    def __init__(self, uow: UnitOfWork, calendar: ProductionCalendar, settings: Settings) -> None:
        self._uow = uow
        self._calendar = calendar
        self._settings = settings

    # ------------------------------------------------------------------ create
    async def create(
        self,
        *,
        user: User,
        payload: CreateBookingRequest,
        idempotency_key: UUID,
    ) -> tuple[Booking, bool]:
        """Возвращает (бронь, повтор_ли_это)."""
        fingerprint = _fingerprint(payload)
        created_key, existing_key = await self._uow.idempotency.try_acquire(
            key=idempotency_key, user_id=user.id, request_hash=fingerprint
        )

        if created_key is None:
            # Ключ уже использован: либо честный повтор, либо противоречие.
            return await self._replay(
                existing_key=existing_key,
                user=user,
                fingerprint=fingerprint,
            )

        assert created_key is not None

        starts_at = payload.starts_at.astimezone(timezone.utc)
        ends_at = payload.ends_at.astimezone(timezone.utc)

        # Внешний вызов — до блокировок: медленный календарь не держит строку.
        local_day = starts_at.astimezone(self._settings.timezone).date()
        workday = await self._calendar.is_working_day(local_day)
        if not workday.is_working:
            raise NonWorkingDay(
                "Выбранная дата — нерабочий день",
                details=[
                    detail(
                        "starts_at",
                        "business_rule",
                        "Бронирование в нерабочий день недоступно",
                    )
                ],
            )

        # Сериализация по сотруднику: лимит нельзя обойти параллельными запросами.
        await self._uow.users.lock_user(user.id)

        resource = await self._uow.resources.get(payload.resource_id)
        if resource is None:
            raise NotFound("Переговорная не найдена")
        if not resource.is_active:
            raise ResourceInactive()

        conflicts = await self._uow.bookings.overlapping(
            resource_id=resource.id, starts_at=starts_at, ends_at=ends_at
        )
        if conflicts:
            raise SlotTaken()

        active = await self._uow.bookings.count_active_for_user(user.id)
        if active >= self._settings.booking_active_limit:
            raise BookingLimitReached(
                f"У сотрудника уже {active} активных броней, "
                f"лимит — {self._settings.booking_active_limit}"
            )

        booking = Booking(
            resource_id=resource.id,
            user_id=user.id,
            starts_at=starts_at,
            ends_at=ends_at,
            status=BookingStatus.PENDING.value,
            comment=payload.comment,
            calendar_data_stale=workday.stale,
        )
        try:
            await self._uow.bookings.add(booking)
        except IntegrityError as exc:
            if is_overlap_violation(exc):
                # Гонку проиграл другой запрос — отдаём тот же код, что и
                # при проверке в сервисе, чтобы клиент не различал случаи.
                raise SlotTaken() from exc
            raise

        await self._uow.idempotency.attach_booking(created_key, booking.id)
        return booking, False

    async def _replay(
        self,
        *,
        existing_key,
        user: User,
        fingerprint: str,
    ) -> tuple[Booking, bool]:
        if existing_key is None:  # ключ занят, но строку не видно — аномалия
            raise Conflict("Запрос с этим ключом уже обрабатывается")
        if existing_key.user_id != user.id or existing_key.request_hash != fingerprint:
            raise IdempotencyMismatch()
        if existing_key.booking_id is None:
            raise Conflict("Запрос с этим ключом ещё выполняется")
        booking = await self._uow.bookings.get(existing_key.booking_id)
        if booking is None:
            raise NotFound("Бронь не найдена")
        return booking, True

    # -------------------------------------------------------------------- read
    async def get(self, *, user: User, booking_id: int) -> Booking:
        booking = await self._uow.bookings.get(booking_id)
        if booking is None:
            raise NotFound("Бронь не найдена")
        if booking.user_id != user.id and not user.is_admin:
            raise Forbidden("Бронь принадлежит другому сотруднику")
        return booking

    async def list(
        self,
        *,
        user: User,
        resource_id: int | None,
        status: str | None,
        from_dt: datetime | None,
        to_dt: datetime | None,
        sort: str,
        limit: int | None,
        offset: int,
    ) -> tuple[list[Booking], Pagination]:
        field, descending = self._parse_sort(sort)
        page_size = self._settings.default_page_size if limit is None else limit
        page_size = max(1, min(page_size, self._settings.max_page_size))

        rows, total = await self._uow.bookings.list(
            user_id=None if user.is_admin else user.id,
            resource_id=resource_id,
            status=status,
            from_dt=from_dt.astimezone(timezone.utc) if from_dt else None,
            to_dt=to_dt.astimezone(timezone.utc) if to_dt else None,
            order_by=order_expression(field, descending),
            limit=page_size,
            offset=offset,
        )
        pagination = Pagination(
            total=total,
            limit=page_size,
            offset=offset,
            has_more=offset + len(rows) < total,
        )
        return rows, pagination

    @staticmethod
    def _parse_sort(sort: str) -> tuple[str, bool]:
        raw = (sort or "starts_at").strip()
        descending = raw.startswith("-")
        field = raw[1:] if descending else raw
        if field not in SORT_FIELDS:
            raise InvalidRequest(
                f"Недопустимое значение параметра sort: {sort}",
                details=[
                    detail(
                        "sort",
                        "enum",
                        "Допустимые поля: " + ", ".join(SORT_FIELDS),
                    )
                ],
            )
        return field, descending

    # ------------------------------------------------------------------ status
    async def confirm(self, *, user: User, booking_id: int) -> Booking:
        booking = await self._locked_booking(booking_id)
        self._ensure_owner(user, booking)
        if booking.status == BookingStatus.CANCELLED.value:
            raise InvalidState("Отменённую бронь нельзя подтвердить")
        if booking.status == BookingStatus.CONFIRMED.value:
            return booking  # повторное подтверждение идемпотентно
        booking.status = BookingStatus.CONFIRMED.value
        await self._uow.flush()
        return booking

    async def cancel(self, *, user: User, booking_id: int) -> Booking:
        booking = await self._locked_booking(booking_id)
        self._ensure_owner(user, booking)
        if booking.status == BookingStatus.CANCELLED.value:
            raise InvalidState("Бронь уже отменена")
        await self._release(booking)
        return booking

    async def _locked_booking(self, booking_id: int) -> Booking:
        """FOR UPDATE: два одновременных перехода не разойдутся в статусах."""
        booking = await self._uow.bookings.lock(booking_id)
        if booking is None:
            raise NotFound("Бронь не найдена")
        return booking

    @staticmethod
    def _ensure_owner(user: User, booking: Booking) -> None:
        if booking.user_id != user.id:
            raise Forbidden("Операция доступна только владельцу брони")

    # ----------------------------------------------------------------- expiry
    async def expire_pending(self, *, now: datetime | None = None) -> int:
        moment = now or datetime.now(timezone.utc)
        threshold = moment - timedelta(minutes=self._settings.pending_booking_ttl_minutes)
        expired = await self._uow.bookings.expire_pending(created_before=threshold, limit=200)
        for booking in expired:
            await self._release(booking)
        return len(expired)

    async def _release(self, booking: Booking) -> None:
        """Освобождает слот: бронь переходит в cancelled и перестаёт занимать время.

        Отдельного шага «вернуть слот в продажу» нет: занятость считается по
        активным броням, поэтому после смены статуса интервал сразу свободен.
        """
        booking.status = BookingStatus.CANCELLED.value
        await self._uow.flush()


def to_response(booking: Booking) -> BookingResponse:
    return BookingResponse.model_validate(booking)


def to_responses(bookings: list[Booking]) -> list[BookingResponse]:
    return [BookingResponse.model_validate(item) for item in bookings]
