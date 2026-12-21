"""Общие помощники тестов: рабочая дата и часовой пояс брифа."""

from __future__ import annotations

from datetime import date, timedelta, timezone

MSK = timezone(timedelta(hours=3))


def next_working_day(offset_days: int = 7) -> date:
    """Ближайший будний день не раньше offset_days — как в приёмочных тестах."""
    day = date.today() + timedelta(days=offset_days)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day
