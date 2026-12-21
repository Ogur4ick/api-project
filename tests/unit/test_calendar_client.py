"""Клиент календаря: повторы, отказ, кэш. Сеть подменяется MockTransport."""

from __future__ import annotations

import httpx
import pytest

from app.clients.calendar import ProductionCalendar
from app.config import Settings


def settings(**overrides) -> Settings:
    base = {
        "calendar_base_url": "http://calendar.test",
        "calendar_max_attempts": 3,
        "calendar_backoff_base": 0.0,
        "calendar_backoff_jitter": 0.0,
        "calendar_connect_timeout": 1.0,
        "calendar_read_timeout": 1.0,
    }
    base.update(overrides)
    return Settings(**base)


def build_calendar(handler, **overrides) -> tuple[ProductionCalendar, list[str]]:
    calls: list[str] = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return handler(request)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(recording), base_url="http://calendar.test"
    )
    return ProductionCalendar(client, settings(**overrides)), calls


async def test_working_day_and_day_off_are_parsed():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="0" if request.url.path == "/20260901" else "1")

    calendar, _ = build_calendar(handler)
    from datetime import date

    working = await calendar.is_working_day(date(2026, 9, 1))
    weekend = await calendar.is_working_day(date(2026, 9, 5))
    assert (working.is_working, working.stale) == (True, False)
    assert (weekend.is_working, weekend.stale) == (False, False)


async def test_server_error_is_retried_then_succeeds():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, text="unavailable")
        return httpx.Response(200, text="0")

    calendar, calls = build_calendar(handler)
    from datetime import date

    result = await calendar.is_working_day(date(2026, 9, 1))
    assert result == (result.__class__(is_working=True, stale=False))
    assert len(calls) == 2, "5xx должен повторяться"


async def test_client_error_is_not_retried():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad")

    calendar, calls = build_calendar(handler)
    from datetime import date

    result = await calendar.is_working_day(date(2026, 9, 1))
    assert len(calls) == 1, "4xx повторять бессмысленно"
    assert result.stale is True
    assert result.is_working is True  # 1 сентября 2026 — вторник


async def test_outage_falls_back_to_weekday_rule():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    calendar, calls = build_calendar(handler)
    from datetime import date

    result = await calendar.is_working_day(date(2026, 9, 5))  # суббота
    assert len(calls) == 3, "должны быть исчерпаны все попытки"
    assert result.stale is True
    assert result.is_working is False


async def test_timeout_falls_back():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    calendar, calls = build_calendar(handler)
    from datetime import date

    result = await calendar.is_working_day(date(2026, 9, 1))
    assert result.stale is True
    assert len(calls) == 3


async def test_successful_answer_is_cached():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="0")

    calendar, calls = build_calendar(handler)
    from datetime import date

    await calendar.is_working_day(date(2026, 9, 1))
    await calendar.is_working_day(date(2026, 9, 1))
    assert len(calls) == 1, "повторное бронирование на тот же день не ходит в календарь"
    assert calendar.cache_size == 1


async def test_stale_result_is_not_cached():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    calendar, calls = build_calendar(handler)
    from datetime import date

    await calendar.is_working_day(date(2026, 9, 1))
    await calendar.is_working_day(date(2026, 9, 1))
    assert calendar.cache_size == 0, "приблизительный ответ нельзя запомнить как факт"
    assert len(calls) == 6


@pytest.mark.parametrize("payload", ["100", "", "kek"])
async def test_unexpected_payload_falls_back_to_weekday_rule(payload: str):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=payload)

    calendar, _ = build_calendar(handler, calendar_max_attempts=1)
    from datetime import date

    result = await calendar.is_working_day(date(2026, 9, 1))
    assert result.stale is True
