"""Поведение серий на живой схеме: создание, конфликты, пропуски, отмена."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select, update

from app.clients.calendar import WorkdayInfo
from app.config import Settings
from app.errors import (
    Forbidden,
    InvalidState,
    ResourceInactive,
    SeriesConflict,
    SeriesDuplicate,
    SeriesEmpty,
    SeriesTooLong,
)
from app.models.booking import Booking, BookingStatus
from app.models.recurring import BookingSeries, BookingSeriesOccurrence, SeriesStatus
from app.models.resource import Resource
from app.schemas.bookings import CreateBookingRequest
from app.schemas.recurring import CreateRecurringBookingRequest
from app.services.bookings import BookingService
from app.services.recurring import RecurringService
from tests.unit.helpers import MSK

# Вторник — как в примере из брифа: «каждый вторник в 10:00».
TUESDAY = date(2027, 1, 5)
assert TUESDAY.weekday() == 1


class CalendarWithHolidays:
    """Календарь, который считает нерабочими конкретные даты."""

    def __init__(self, holidays: set[date]) -> None:
        self.holidays = holidays

    async def is_working_day(self, day: date) -> WorkdayInfo:
        return WorkdayInfo(is_working=day not in self.holidays, stale=False)


def body(
    resource_id: int,
    *,
    weeks: int = 4,
    frequency: str = "weekly",
    day: date = TUESDAY,
    hour: int = 10,
    minutes: int = 60,
    comment: str = "серия",
) -> dict:
    starts = datetime.combine(day, time(hour, 0), tzinfo=MSK)
    return {
        "resource_id": resource_id,
        "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(minutes=minutes)).isoformat(),
        "until": (starts.date() + timedelta(weeks=weeks - 1)).isoformat(),
        "frequency": frequency,
        "comment": comment,
    }


async def make_user(uow, username: str):
    user = await uow.users.get_by_username(username)
    assert user is not None
    return user


async def make_resource(uow, *, is_active: bool = True) -> Resource:
    return await uow.resources.add(
        Resource(name=f"Room-{uuid.uuid4().hex[:6]}", capacity=6, is_active=is_active)
    )


def service(uow, calendar, settings) -> RecurringService:
    return RecurringService(uow, calendar, settings)


async def count_bookings(session, user_id: int) -> int:
    return int(
        await session.scalar(
            select(func.count()).select_from(Booking).where(Booking.user_id == user_id)
        )
        or 0
    )


# --------------------------------------------------------------- успешный путь
async def test_series_creates_weekly_bookings(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)

    series = await service(uow, calendar, settings).create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()

    assert series.status == SeriesStatus.ACTIVE.value
    assert series.weekday == 1
    assert series.local_start_time == time(10, 0)
    assert series.valid_from == TUESDAY

    occurrences = await uow.recurring.occurrences(series.id)
    assert len(occurrences) == 4
    dates = [occ.occurs_on for occ, _ in occurrences]
    assert dates == [TUESDAY + timedelta(weeks=index) for index in range(4)]
    # Вхождения сразу подтверждены: иначе фоновая задача сняла бы их через 15 минут.
    assert {booking.status for _, booking in occurrences} == {BookingStatus.CONFIRMED.value}
    # Каждая встреча видна обычным списком броней ядра.
    assert await count_bookings(session, alice.id) == 4


async def test_biweekly_series_uses_fourteen_day_step(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)

    series = await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateRecurringBookingRequest.model_validate(
            body(room.id, weeks=9, frequency="biweekly")
        ),
    )
    await session.commit()

    occurrences = await uow.recurring.occurrences(series.id)
    dates = [occ.occurs_on for occ, _ in occurrences]
    assert dates == [
        TUESDAY,
        TUESDAY + timedelta(weeks=2),
        TUESDAY + timedelta(weeks=4),
        TUESDAY + timedelta(weeks=6),
        TUESDAY + timedelta(weeks=8),
    ]


async def test_detail_contains_occurrences_and_counts(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    service_ = service(uow, calendar, settings)

    series = await service_.create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()

    detail = await service_.detail(user=alice, series_id=series.id)
    assert detail.occurrences_total == 4
    assert len(detail.occurrences) == 4
    assert detail.occurrences[0].starts_at.utcoffset() == timedelta(0)
    assert detail.skipped_dates == []


# ------------------------------------------------------------------- конфликты
async def test_conflict_in_one_occurrence_rejects_whole_series(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    alice_id = alice.id
    bob = await make_user(uow, "bob")
    room = await make_resource(uow)

    # bob занимает третье вхождение — серия alice должна отвалиться целиком.
    third = datetime.combine(TUESDAY + timedelta(weeks=2), time(10, 0), tzinfo=MSK)
    await BookingService(uow, calendar, settings).create(
        user=bob,
        payload=CreateBookingRequest.model_validate(
            {
                "resource_id": room.id,
                "starts_at": third.isoformat(),
                "ends_at": (third + timedelta(hours=1)).isoformat(),
            }
        ),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()

    with pytest.raises(SeriesConflict) as error:
        await service(uow, calendar, settings).create(
            user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
        )
    await session.rollback()

    assert any("2027-01-19" in item["message"] for item in error.value.details)
    # Атомарность: ни одной брони alice и ни одной серии в базе.
    assert await count_bookings(session, alice_id) == 0
    assert await session.scalar(select(func.count()).select_from(BookingSeries)) == 0
    assert await session.scalar(select(func.count()).select_from(BookingSeriesOccurrence)) == 0


async def test_duplicate_series_is_rejected(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    service_ = service(uow, calendar, settings)

    await service_.create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()

    with pytest.raises(SeriesDuplicate):
        await service_.create(
            user=alice,
            payload=CreateRecurringBookingRequest.model_validate(
                body(room.id, weeks=2, comment="та же серия")
            ),
        )


async def test_inactive_resource_is_rejected(uow, calendar, settings):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow, is_active=False)

    with pytest.raises(ResourceInactive):
        await service(uow, calendar, settings).create(
            user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
        )


async def test_too_many_occurrences_is_rejected(uow, calendar):
    """Горизонт в схеме (366 дней) и предел вхождений — разные правила."""
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    narrow = Settings(app_timezone="Europe/Moscow", recurring_max_occurrences=2)

    payload = CreateRecurringBookingRequest.model_validate(body(room.id, weeks=4))
    with pytest.raises(SeriesTooLong):
        await service(uow, calendar, narrow).create(user=alice, payload=payload)


# --------------------------------------------------------------- нерабочие дни
async def test_non_working_day_is_skipped(uow, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    holiday = TUESDAY + timedelta(weeks=1)
    calendar = CalendarWithHolidays({holiday})

    series = await service(uow, calendar, settings).create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()

    assert [value for value in series.skipped_dates] == [holiday.isoformat()]
    occurrences = await uow.recurring.occurrences(series.id)
    assert len(occurrences) == 3
    assert holiday not in [occ.occurs_on for occ, _ in occurrences]


async def test_series_without_working_days_is_rejected(uow, settings):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    calendar = CalendarWithHolidays({TUESDAY, TUESDAY + timedelta(weeks=1)})

    with pytest.raises(SeriesEmpty):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateRecurringBookingRequest.model_validate(body(room.id, weeks=2)),
        )


# --------------------------------------------------------------------- отмена
async def test_cancel_series_cancels_only_future_occurrences(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    service_ = service(uow, calendar, settings)

    series = await service_.create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()

    # Первое вхождение «состоялось»: сдвигаем его в прошлое.
    first_booking = (await uow.recurring.occurrences(series.id))[0][1]
    past_start = datetime.now(MSK) - timedelta(days=7)
    await session.execute(
        update(Booking)
        .where(Booking.id == first_booking.id)
        .values(starts_at=past_start, ends_at=past_start + timedelta(hours=1))
    )
    await session.commit()

    detail = await service_.cancel(user=alice, series_id=series.id)
    await session.commit()

    assert detail.status == SeriesStatus.CANCELLED.value
    statuses = {
        booking.id: booking.status for _, booking in await uow.recurring.occurrences(series.id)
    }
    assert statuses[first_booking.id] == BookingStatus.CONFIRMED.value
    assert all(
        status == BookingStatus.CANCELLED.value
        for booking_id, status in statuses.items()
        if booking_id != first_booking.id
    )


async def test_cancel_twice_returns_invalid_state(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    service_ = service(uow, calendar, settings)

    series = await service_.create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()
    await service_.cancel(user=alice, series_id=series.id)
    await session.commit()

    with pytest.raises(InvalidState):
        await service_.cancel(user=alice, series_id=series.id)


async def test_foreign_series_is_visible_only_to_admin(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    bob = await make_user(uow, "bob")
    admin = await make_user(uow, "admin")
    room = await make_resource(uow)
    service_ = service(uow, calendar, settings)

    series = await service_.create(
        user=alice, payload=CreateRecurringBookingRequest.model_validate(body(room.id))
    )
    await session.commit()

    with pytest.raises(Forbidden):
        await service_.detail(user=bob, series_id=series.id)
    with pytest.raises(Forbidden):
        await service_.cancel(user=bob, series_id=series.id)

    assert (await service_.detail(user=admin, series_id=series.id)).id == series.id

    own, _ = await service_.list(user=bob, resource_id=None, status=None, limit=None, offset=0)
    assert own == []
    everything, pagination = await service_.list(
        user=admin, resource_id=None, status=None, limit=None, offset=0
    )
    assert pagination.total == 1
    assert everything[0].occurrences_total == 4
