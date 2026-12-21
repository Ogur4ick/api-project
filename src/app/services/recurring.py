"""Сценарии повторяющихся броней.

Серия — это правило плюс набор обычных броней ядра, созданных за один проход.
Три правила, за которые отвечает этот слой:

* атомарность — серия создаётся целиком или не создаётся вовсе: если хотя бы
  одно вхождение конфликтует, откатывается вся транзакция и клиент получает
  409 SERIES_CONFLICT со списком проблемных дат;
* календарь — нерабочие дни не переносятся, а пропускаются и попадают в
  `skipped_dates`, чтобы расписание не «съезжало» с выбранного дня недели;
* статус — вхождения создаются сразу `confirmed`: у серии нет смысла в
  пятнадцатиминутном подтверждении, иначе фоновая задача отменила бы её.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone

from sqlalchemy.exc import IntegrityError

from app.clients.calendar import ProductionCalendar
from app.config import Settings
from app.db.constraints import is_overlap_violation
from app.db.session import UnitOfWork
from app.domain.intervals import overlaps
from app.domain.recurrence import occurrence_dates, step_days, weekday_name
from app.errors import (
    Forbidden,
    InvalidState,
    NotFound,
    ResourceInactive,
    SeriesConflict,
    SeriesDuplicate,
    SeriesEmpty,
    SeriesTooLong,
    detail,
)
from app.models.booking import Booking, BookingStatus
from app.models.recurring import (
    BookingSeries,
    BookingSeriesOccurrence,
    SeriesStatus,
)
from app.models.user import User
from app.schemas.common import Pagination
from app.schemas.recurring import (
    CreateRecurringBookingRequest,
    RecurringBookingDetail,
    RecurringBookingResponse,
    RecurringOccurrence,
)

# Сколько проблемных дат показывать в details: остальные видны в карточке серии.
MAX_CONFLICT_DETAILS = 5


class RecurringService:
    def __init__(self, uow: UnitOfWork, calendar: ProductionCalendar, settings: Settings) -> None:
        self._uow = uow
        self._calendar = calendar
        self._settings = settings

    # ------------------------------------------------------------------ create
    async def create(self, *, user: User, payload: CreateRecurringBookingRequest) -> BookingSeries:
        zone = self._settings.timezone
        anchor_local = payload.starts_at.astimezone(zone)
        anchor_date = anchor_local.date()
        local_start = anchor_local.time().replace(tzinfo=None)
        local_end = payload.ends_at.astimezone(zone).time().replace(tzinfo=None)

        dates = occurrence_dates(
            anchor=anchor_date,
            until=payload.until,
            frequency=payload.frequency.value,
        )
        limit = self._settings.recurring_max_occurrences
        if len(dates) > limit:
            raise SeriesTooLong(
                f"Серия содержит {len(dates)} вхождений, максимум — {limit}",
                details=[
                    detail(
                        "until",
                        "business_rule",
                        f"Сократите период или выберите частоту с большим шагом "
                        f"(шаг {step_days(payload.frequency.value)} дней)",
                    )
                ],
            )

        # Блокировка по сотруднику сериализует создание его серий: проверка
        # дубликата ниже иначе может пройти в двух параллельных запросах.
        await self._uow.users.lock_user(user.id)

        resource = await self._uow.resources.get(payload.resource_id)
        if resource is None:
            raise NotFound("Переговорная не найдена")
        if not resource.is_active:
            raise ResourceInactive()

        duplicate = await self._uow.recurring.find_active_duplicate(
            user_id=user.id,
            resource_id=resource.id,
            weekday=anchor_date.weekday(),
            local_start_time=local_start,
            frequency=payload.frequency.value,
            valid_from=anchor_date,
            valid_until=payload.until,
        )
        if duplicate is not None:
            raise SeriesDuplicate(
                f"Серия с таким расписанием уже есть (id={duplicate.id})",
                details=[
                    detail(
                        "starts_at",
                        "business_rule",
                        "Активная серия на этот день недели и время уже существует",
                    )
                ],
            )

        # Внешний календарь — до вставок: сетевые вызовы не держат блокировки.
        working: list[date] = []
        skipped: list[date] = []
        stale = False
        for day in dates:
            info = await self._calendar.is_working_day(day)
            stale = stale or info.stale
            if info.is_working:
                working.append(day)
            else:
                skipped.append(day)

        if not working:
            raise SeriesEmpty(
                "В выбранном периоде нет рабочих дней",
                details=[
                    detail(
                        "until",
                        "business_rule",
                        "Все вхождения серии попали на нерабочие дни",
                    )
                ],
            )

        intervals = [(day, *self._bounds(day, local_start, local_end)) for day in working]
        busy = await self._uow.recurring.busy_in_window(
            resource_id=resource.id,
            window_start=min(start for _, start, _ in intervals),
            window_end=max(end for _, _, end in intervals),
        )
        conflicts = [
            day
            for day, start, end in intervals
            if any(overlaps(start, end, busy_start, busy_end) for busy_start, busy_end in busy)
        ]
        if conflicts:
            raise SeriesConflict(
                f"Серия не создана: занятых вхождений — {len(conflicts)}",
                details=[
                    detail(
                        "starts_at",
                        "business_rule",
                        f"{day.isoformat()}: интервал уже занят другой бронью",
                    )
                    for day in conflicts[:MAX_CONFLICT_DETAILS]
                ],
            )

        series = BookingSeries(
            resource_id=resource.id,
            user_id=user.id,
            weekday=anchor_date.weekday(),
            local_start_time=local_start,
            local_end_time=local_end,
            frequency=payload.frequency.value,
            valid_from=anchor_date,
            valid_until=payload.until,
            status=SeriesStatus.ACTIVE.value,
            comment=payload.comment,
            skipped_dates=[day.isoformat() for day in skipped],
        )
        await self._uow.recurring.add_series(series)

        try:
            for day, start, end in intervals:
                booking = Booking(
                    resource_id=resource.id,
                    user_id=user.id,
                    starts_at=start,
                    ends_at=end,
                    # Серия сразу подтверждена: pending истёк бы через 15 минут.
                    status=BookingStatus.CONFIRMED.value,
                    comment=payload.comment,
                    calendar_data_stale=stale,
                )
                await self._uow.bookings.add(booking)
                await self._uow.recurring.add_occurrence(
                    BookingSeriesOccurrence(
                        series_id=series.id,
                        booking_id=booking.id,
                        occurs_on=day,
                    )
                )
            await self._uow.flush()
        except IntegrityError as exc:
            if is_overlap_violation(exc):
                # Гонку проиграл другой запрос: слот заняли между проверкой и
                # вставкой. Код тот же, что и у проверки, — клиенту не нужно
                # различать эти случаи.
                raise SeriesConflict() from exc
            raise
        return series

    # -------------------------------------------------------------------- read
    async def list(
        self,
        *,
        user: User,
        resource_id: int | None,
        status: str | None,
        limit: int | None,
        offset: int,
    ) -> tuple[list[RecurringBookingResponse], Pagination]:
        page_size = self._settings.default_page_size if limit is None else limit
        page_size = max(1, min(page_size, self._settings.max_page_size))
        rows, total = await self._uow.recurring.list(
            user_id=None if user.is_admin else user.id,
            resource_id=resource_id,
            status=status,
            limit=page_size,
            offset=offset,
        )
        counts = await self._uow.recurring.count_occurrences_by_series([row.id for row in rows])
        pagination = Pagination(
            total=total,
            limit=page_size,
            offset=offset,
            has_more=offset + len(rows) < total,
        )
        return [to_response(row, counts.get(row.id, 0)) for row in rows], pagination

    async def detail(self, *, user: User, series_id: int) -> RecurringBookingDetail:
        series = await self._owned_series(user=user, series_id=series_id)
        occurrences = await self._uow.recurring.occurrences(series.id)
        return to_detail(series, occurrences)

    # ------------------------------------------------------------------ cancel
    async def cancel(self, *, user: User, series_id: int) -> RecurringBookingDetail:
        series = await self._uow.recurring.lock(series_id)
        if series is None:
            raise NotFound("Серия не найдена")
        if series.user_id != user.id:
            raise Forbidden("Отменить серию может только её владелец")
        if series.status == SeriesStatus.CANCELLED.value:
            raise InvalidState("Серия уже отменена")

        now = datetime.now(timezone.utc)
        occurrences = await self._uow.recurring.occurrences(series.id)
        for _, booking in occurrences:
            # Прошедшие вхождения не трогаем: они уже состоялись, отмена
            # задним числом исказила бы историю и статистику.
            if booking.starts_at <= now:
                continue
            if booking.status in BookingStatus.active():
                booking.status = BookingStatus.CANCELLED.value

        series.status = SeriesStatus.CANCELLED.value
        await self._uow.flush()
        return to_detail(series, await self._uow.recurring.occurrences(series.id))

    # ---------------------------------------------------------------- helpers
    async def _owned_series(self, *, user: User, series_id: int) -> BookingSeries:
        series = await self._uow.recurring.get(series_id)
        if series is None:
            raise NotFound("Серия не найдена")
        if series.user_id != user.id and not user.is_admin:
            raise Forbidden("Серия принадлежит другому сотруднику")
        return series

    def _bounds(self, day: date, local_start: time, local_end: time) -> tuple[datetime, datetime]:
        """Локальные дата+время -> пара aware-моментов в UTC."""
        zone = self._settings.timezone
        start_local = datetime.combine(day, local_start, tzinfo=zone)
        end_local = datetime.combine(day, local_end, tzinfo=zone)
        return (
            start_local.astimezone(timezone.utc),
            end_local.astimezone(timezone.utc),
        )


def to_response(series: BookingSeries, occurrences_total: int) -> RecurringBookingResponse:
    return RecurringBookingResponse(
        id=series.id,
        resource_id=series.resource_id,
        user_id=series.user_id,
        weekday=series.weekday,
        weekday_name=weekday_name(series.weekday),
        local_start_time=series.local_start_time,
        local_end_time=series.local_end_time,
        frequency=series.frequency,
        valid_from=series.valid_from,
        valid_until=series.valid_until,
        status=series.status,
        comment=series.comment,
        occurrences_total=occurrences_total,
        created_at=series.created_at,
    )


def to_detail(
    series: BookingSeries,
    occurrences: list[tuple[BookingSeriesOccurrence, Booking]] | tuple,
) -> RecurringBookingDetail:
    rows = [
        RecurringOccurrence(
            booking_id=booking.id,
            starts_at=booking.starts_at,
            ends_at=booking.ends_at,
            status=booking.status,
        )
        for _, booking in occurrences
    ]
    base = to_response(series, len(rows))
    return RecurringBookingDetail(
        **base.model_dump(),
        occurrences=rows,
        skipped_dates=[date.fromisoformat(value) for value in series.skipped_dates],
    )
