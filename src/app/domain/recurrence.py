"""Чистые функции расписания повторяющихся броней.

Серия задаётся якорем (первое вхождение) и шагом в днях: weeklу — каждые 7 дней,
biweekly — каждые 14. Никаких обращений к БД и времени «сейчас» здесь нет,
поэтому функции легко проверяются модульными тестами.
"""

from __future__ import annotations

from datetime import date, timedelta

WEEKDAY_NAMES = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)

FREQUENCY_STEP_DAYS = {
    "weekly": 7,
    "biweekly": 14,
}


def step_days(frequency: str) -> int:
    """Шаг расписания в днях. Неизвестная частота — ошибка программиста."""
    return FREQUENCY_STEP_DAYS[frequency]


def occurrence_dates(*, anchor: date, until: date, frequency: str) -> list[date]:
    """Даты всех вхождений серии, начиная с anchor и по until включительно.

    Шаг фиксирован в днях, поэтому вхождение всегда попадает на тот же день
    недели, что и якорь: 7 и 14 кратны неделе.
    """
    if until < anchor:
        return []
    step = timedelta(days=step_days(frequency))
    dates: list[date] = []
    current = anchor
    while current <= until:
        dates.append(current)
        current += step
    return dates


def weekday_name(weekday: int) -> str:
    """Название дня недели по номеру (понедельник — 0), для сообщений об ошибках."""
    return WEEKDAY_NAMES[weekday]
