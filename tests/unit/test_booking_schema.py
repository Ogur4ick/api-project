"""Валидация тела запроса на создание брони (правила времени)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from app.schemas.bookings import CreateBookingRequest
from tests.unit.helpers import MSK, next_working_day


def payload(**overrides) -> dict:
    day = next_working_day()
    starts = datetime.combine(day, time(10, 0), tzinfo=MSK)
    body = {
        "resource_id": 1,
        "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(hours=1)).isoformat(),
        "comment": "unit",
    }
    body.update(overrides)
    return body


def issues(body: dict) -> list[str]:
    with pytest.raises(ValidationError) as error:
        CreateBookingRequest.model_validate(body)
    return [item["type"] for item in error.value.errors()]


def test_valid_payload_passes():
    model = CreateBookingRequest.model_validate(payload())
    assert model.resource_id == 1


def test_zero_and_short_duration_are_rejected():
    body = payload()
    body["ends_at"] = body["starts_at"]
    assert "business_rule" in issues(body)

    short = payload()
    start = datetime.fromisoformat(short["starts_at"])
    short["ends_at"] = (start + timedelta(minutes=10)).isoformat()
    assert "business_rule" in issues(short)


def test_duration_above_eight_hours_is_rejected():
    body = payload()
    start = datetime.fromisoformat(body["starts_at"])
    body["ends_at"] = (start + timedelta(hours=8, minutes=15)).isoformat()
    assert "business_rule" in issues(body)


def test_start_not_multiple_of_fifteen_minutes_is_rejected():
    day = next_working_day()
    starts = datetime.combine(day, time(10, 7), tzinfo=MSK)
    assert "business_rule" in issues(
        payload(
            starts_at=starts.isoformat(),
            ends_at=(starts + timedelta(hours=1)).isoformat(),
        )
    )


def test_past_start_is_rejected():
    past = datetime.combine(date.today() - timedelta(days=1), time(10, 0), tzinfo=MSK)
    assert "business_rule" in issues(
        payload(
            starts_at=past.isoformat(),
            ends_at=(past + timedelta(hours=1)).isoformat(),
        )
    )


def test_naive_datetime_is_rejected():
    body = payload(starts_at="2030-01-08T10:00:00", ends_at="2030-01-08T11:00:00")
    assert issues(body), "время без часового пояса неоднозначно"


def test_client_cannot_set_status_or_owner():
    body = payload(status="confirmed", user_id=999, id=42, calendar_data_stale=True)
    model = CreateBookingRequest.model_validate(body)
    dumped = model.model_dump()
    assert "status" not in dumped
    assert "user_id" not in dumped
    assert "id" not in dumped
