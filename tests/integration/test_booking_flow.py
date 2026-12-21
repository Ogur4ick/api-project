"""Поведение сервисного слоя на живой схеме: статусы, лимит, идемпотентность."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.errors import (
    BookingLimitReached,
    Forbidden,
    IdempotencyMismatch,
    InvalidState,
    NonWorkingDay,
    ResourceInactive,
    SlotTaken,
)
from app.models.booking import Booking, BookingStatus
from app.models.resource import Resource
from app.schemas.bookings import CreateBookingRequest
from app.services.bookings import BookingService
from app.services.resources import ResourceService
from tests.unit.helpers import MSK, next_working_day


def body(resource_id: int, hour: int = 10, minutes: int = 60, day=None) -> dict:
    day = day or next_working_day()
    starts = datetime.combine(day, time(hour, 0), tzinfo=MSK)
    return {
        "resource_id": resource_id,
        "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(minutes=minutes)).isoformat(),
        "comment": "integration",
    }


async def make_user(uow, username: str):
    user = await uow.users.get_by_username(username)
    assert user is not None, "миграция должна создать учебных пользователей"
    return user


async def make_resource(uow, *, is_active: bool = True) -> Resource:
    return await uow.resources.add(
        Resource(name=f"Room-{uuid.uuid4().hex[:6]}", capacity=6, is_active=is_active)
    )


def service(uow, calendar, settings) -> BookingService:
    return BookingService(uow, calendar, settings)


# --------------------------------------------------------------- успешный путь
async def test_create_booking_is_pending_and_uses_calendar(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)

    booking, replay = await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()

    assert replay is False
    assert booking.status == BookingStatus.PENDING.value
    assert booking.user_id == alice.id
    assert booking.calendar_data_stale is False
    assert calendar.calls, "календарь должен быть опрошен хотя бы раз"


async def test_stale_calendar_is_flagged(uow, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    from tests.integration.conftest import FakeCalendar

    stale_calendar = FakeCalendar(stale=True)
    booking, _ = await service(uow, stale_calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id, hour=9)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()
    assert booking.calendar_data_stale is True


# ------------------------------------------------------- гарантия в самой схеме
async def test_database_constraint_blocks_overlap_without_service_check(uow, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    day = next_working_day()
    first_start = datetime.combine(day, time(10, 0), tzinfo=MSK)

    await uow.bookings.add(
        Booking(
            resource_id=room.id,
            user_id=alice.id,
            starts_at=first_start,
            ends_at=first_start + timedelta(hours=2),
            status=BookingStatus.PENDING.value,
        )
    )
    with pytest.raises(IntegrityError) as error:
        # Сервисных проверок нет: вставка идёт прямо в таблицу.
        await uow.bookings.add(
            Booking(
                resource_id=room.id,
                user_id=alice.id,
                starts_at=first_start + timedelta(hours=1),
                ends_at=first_start + timedelta(hours=3),
                status=BookingStatus.PENDING.value,
            )
        )
    assert "23P01" in str(error.value.orig) or "bookings_no_overlap" in str(error.value.orig)
    await session.rollback()


async def test_cancelled_row_does_not_hold_the_slot(uow, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    day = next_working_day()
    start = datetime.combine(day, time(10, 0), tzinfo=MSK)

    await uow.bookings.add(
        Booking(
            resource_id=room.id,
            user_id=alice.id,
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            status=BookingStatus.CANCELLED.value,
        )
    )
    # Пересекающаяся активная бронь должна пройти: WHERE статус <> cancelled.
    await uow.bookings.add(
        Booking(
            resource_id=room.id,
            user_id=alice.id,
            starts_at=start,
            ends_at=start + timedelta(hours=1),
            status=BookingStatus.PENDING.value,
        )
    )
    await session.commit()


# --------------------------------------------------------------- идемпотентность
async def test_replay_with_same_key_returns_same_booking(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    key = uuid.uuid4()
    payload = CreateBookingRequest.model_validate(body(room.id))

    first, replay_first = await service(uow, calendar, settings).create(
        user=alice, payload=payload, idempotency_key=key
    )
    await session.commit()
    second, replay_second = await service(uow, calendar, settings).create(
        user=alice, payload=payload, idempotency_key=key
    )
    await session.commit()

    assert replay_first is False and replay_second is True
    assert first.id == second.id
    total = await uow.bookings.count_active_for_user(alice.id)
    assert total == 1


async def test_same_key_different_body_is_conflict(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    key = uuid.uuid4()

    await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id, hour=10)),
        idempotency_key=key,
    )
    await session.commit()

    with pytest.raises(IdempotencyMismatch):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id, hour=15)),
            idempotency_key=key,
        )
    await session.rollback()


# ------------------------------------------------------------------- конфликты
async def test_overlap_inside_service_returns_slot_taken(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)

    await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id, hour=10, minutes=120)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()

    with pytest.raises(SlotTaken):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id, hour=11)),
            idempotency_key=uuid.uuid4(),
        )
    await session.rollback()


async def test_adjacent_booking_is_allowed(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)

    for hour in (10, 11):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id, hour=hour)),
            idempotency_key=uuid.uuid4(),
        )
    await session.commit()
    assert await uow.bookings.count_active_for_user(alice.id) == 2


async def test_active_bookings_limit(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)

    for hour in (9, 10, 11, 12, 13):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id, hour=hour)),
            idempotency_key=uuid.uuid4(),
        )
    await session.commit()

    with pytest.raises(BookingLimitReached):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id, hour=14)),
            idempotency_key=uuid.uuid4(),
        )
    await session.rollback()


async def test_inactive_resource_is_conflict(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow, is_active=False)

    with pytest.raises(ResourceInactive):
        await service(uow, calendar, settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id)),
            idempotency_key=uuid.uuid4(),
        )
    await session.rollback()


async def test_non_working_day_is_rejected(uow, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    from tests.integration.conftest import FakeCalendar

    with pytest.raises(NonWorkingDay):
        await service(uow, FakeCalendar(is_working=False), settings).create(
            user=alice,
            payload=CreateBookingRequest.model_validate(body(room.id)),
            idempotency_key=uuid.uuid4(),
        )
    await session.rollback()


# ------------------------------------------------------------- переходы статусов
async def test_cancel_frees_the_slot(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    payload = CreateBookingRequest.model_validate(body(room.id))

    booking, _ = await service(uow, calendar, settings).create(
        user=alice, payload=payload, idempotency_key=uuid.uuid4()
    )
    await session.commit()
    await service(uow, calendar, settings).cancel(user=alice, booking_id=booking.id)
    await session.commit()

    again, replay = await service(uow, calendar, settings).create(
        user=alice, payload=payload, idempotency_key=uuid.uuid4()
    )
    await session.commit()
    assert replay is False and again.id != booking.id


async def test_confirm_after_cancel_is_invalid_state(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    booking, _ = await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()
    await service(uow, calendar, settings).cancel(user=alice, booking_id=booking.id)
    await session.commit()

    with pytest.raises(InvalidState):
        await service(uow, calendar, settings).confirm(user=alice, booking_id=booking.id)
    await session.rollback()


async def test_cannot_cancel_foreign_booking(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    bob = await make_user(uow, "bob")
    room = await make_resource(uow)
    booking, _ = await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()

    with pytest.raises(Forbidden):
        await service(uow, calendar, settings).cancel(user=bob, booking_id=booking.id)
    await session.rollback()


async def test_expiry_worker_cancels_stale_pending(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()

    expired = await service(uow, calendar, settings).expire_pending(
        now=datetime.now(MSK) + timedelta(minutes=16)
    )
    await session.commit()
    assert expired == 1
    assert await uow.bookings.count_active_for_user(alice.id) == 0


async def test_confirmed_booking_is_not_expired(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    booking, _ = await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()
    await service(uow, calendar, settings).confirm(user=alice, booking_id=booking.id)
    await session.commit()

    expired = await service(uow, calendar, settings).expire_pending(
        now=datetime.now(MSK) + timedelta(minutes=30)
    )
    await session.commit()
    assert expired == 0


# -------------------------------------------------------------------- доступность
async def test_availability_excludes_booked_interval(uow, calendar, settings, session):
    alice = await make_user(uow, "alice")
    room = await make_resource(uow)
    day = next_working_day()

    await service(uow, calendar, settings).create(
        user=alice,
        payload=CreateBookingRequest.model_validate(body(room.id, hour=10, day=day)),
        idempotency_key=uuid.uuid4(),
    )
    await session.commit()

    response = await ResourceService(uow, calendar, settings).availability(
        resource_id=room.id, day=day
    )
    booked_start = datetime.combine(day, time(10, 0), tzinfo=MSK)
    assert all(slot.starts_at != booked_start for slot in response.slots)
    # Полуоткрытый интервал: свободное время возобновляется ровно в 11:00.
    assert any(slot.starts_at == booked_start + timedelta(hours=1) for slot in response.slots)


async def test_duration_rule_is_enforced_by_schema():
    with pytest.raises(ValidationError):
        CreateBookingRequest.model_validate(body(1, hour=9, minutes=9 * 60))
