"""Расширение «Повторяющиеся брони»: правила валидации, маршруты и OpenAPI."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.main import create_app
from app.schemas.recurring import CreateRecurringBookingRequest

ANCHOR = date(2027, 1, 5)  # вторник
METHODS = {"get", "post", "put", "patch", "delete"}


def payload(**overrides) -> dict:
    starts = datetime.combine(ANCHOR, time(10, 0), tzinfo=timezone.utc)
    body = {
        "resource_id": 1,
        "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(hours=1)).isoformat(),
        "until": (ANCHOR + timedelta(weeks=3)).isoformat(),
        "frequency": "weekly",
    }
    body.update(overrides)
    return body


def issues(body: dict) -> list[str]:
    with pytest.raises(ValidationError) as error:
        CreateRecurringBookingRequest.model_validate(body)
    return [item["type"] for item in error.value.errors()]


def test_valid_series_keeps_rule_fields():
    model = CreateRecurringBookingRequest.model_validate(payload(comment="каждый вторник"))
    assert model.until == ANCHOR + timedelta(weeks=3)
    assert model.frequency.value == "weekly"
    assert model.comment == "каждый вторник"


def test_series_reuses_booking_time_rules():
    # Кратность 15 минутам, длительность и «в будущем» — те же правила, что у брони.
    assert issues(payload(starts_at="2027-01-05T10:07:00+00:00"))
    assert issues(payload(ends_at="2027-01-05T10:10:00+00:00"))
    assert issues(payload(starts_at="2020-01-07T10:00:00+00:00"))


def test_until_before_anchor_is_rejected():
    assert issues(payload(until="2027-01-04"))


def test_horizon_is_limited_to_one_year():
    assert issues(payload(until="2028-03-01")) == ["business_rule"]
    model = CreateRecurringBookingRequest.model_validate(payload(until="2027-12-28"))
    assert model.until == date(2027, 12, 28)


def test_crossing_midnight_is_rejected():
    body = payload(
        starts_at="2027-01-05T22:00:00+03:00",
        ends_at="2027-01-06T02:00:00+03:00",
    )
    with pytest.raises(ValidationError) as error:
        CreateRecurringBookingRequest.model_validate(body)
    assert "полночь" in error.value.errors()[0]["msg"]


def test_unknown_frequency_is_rejected():
    assert issues(payload(frequency="monthly"))


def test_server_managed_fields_are_ignored():
    model = CreateRecurringBookingRequest.model_validate(
        payload(id=42, user_id=7, status="cancelled", occurrences_total=99)
    )
    assert not hasattr(model, "status")
    assert not hasattr(model, "user_id")


def test_recurring_routes_are_described_in_openapi():
    schema = create_app().openapi()
    paths = schema["paths"]

    assert set(paths["/api/v1/recurring-bookings"]) == {"get", "post"}
    assert set(paths["/api/v1/recurring-bookings/{series_id}"]) == {"get"}
    assert set(paths["/api/v1/recurring-bookings/{series_id}/cancel"]) == {"post"}

    operation_ids = [operation["operationId"] for operation in _operations(paths)]
    assert {
        "createRecurringBooking",
        "listRecurringBookings",
        "getRecurringBooking",
        "cancelRecurringBooking",
    } <= set(operation_ids)
    assert len(operation_ids) == len(set(operation_ids)), "operationId должны быть уникальны"

    created = paths["/api/v1/recurring-bookings"]["post"]
    assert created["responses"]["201"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/RecurringBookingDetail"
    }
    assert created["responses"]["409"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }


def test_recurring_openapi_schemas_expose_rule_and_occurrences():
    schema = create_app().openapi()
    components = schema["components"]["schemas"]

    assert {"weekday", "local_start_time", "frequency", "valid_from", "valid_until"} <= set(
        components["RecurringBookingResponse"]["properties"]
    )
    assert {"occurrences", "skipped_dates"} <= set(
        components["RecurringBookingDetail"]["properties"]
    )
    assert {"booking_id", "starts_at", "ends_at", "status"} <= set(
        components["RecurringOccurrence"]["properties"]
    )


def _operations(paths: dict):
    for methods in paths.values():
        for method, operation in methods.items():
            if method in METHODS:
                yield operation
