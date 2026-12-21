"""Чистые функции про временные интервалы.

Полуоткрытый интервал [start, end): конец одной брони может совпадать с началом
другой. Здесь же приведение «свободных окон» к списку слотов на день.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Interval:
    starts_at: datetime
    ends_at: datetime

    def __post_init__(self) -> None:
        if self.ends_at <= self.starts_at:
            raise ValueError("Интервал должен иметь положительную длительность")


def overlaps(
    left_start: datetime, left_end: datetime, right_start: datetime, right_end: datetime
) -> bool:
    """Пересечение полуоткрытых интервалов: касание концами не считается."""
    return left_start < right_end and right_start < left_end


def is_aligned(moment: datetime, step_minutes: int) -> bool:
    """Начало кратно шагу: секунды и микросекунды должны быть нулевыми."""
    return moment.minute % step_minutes == 0 and moment.second == 0 and moment.microsecond == 0


def duration_of(starts_at: datetime, ends_at: datetime) -> timedelta:
    return ends_at - starts_at


def free_gaps(
    day_start: datetime,
    day_end: datetime,
    busy: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Свободные окна внутри [day_start, day_end) с учётом занятых интервалов.

    Занятые интервалы обрезаются границами дня, сортируются и сливаются, чтобы
    ответ не зависел от порядка броней в выборке.
    """
    clipped: list[tuple[datetime, datetime]] = []
    for starts_at, ends_at in busy:
        left = max(starts_at, day_start)
        right = min(ends_at, day_end)
        if left < right:
            clipped.append((left, right))
    clipped.sort()

    merged: list[tuple[datetime, datetime]] = []
    for left, right in clipped:
        if merged and left <= merged[-1][1]:
            prev_left, prev_right = merged[-1]
            merged[-1] = (prev_left, max(prev_right, right))
        else:
            merged.append((left, right))

    gaps: list[tuple[datetime, datetime]] = []
    cursor = day_start
    for left, right in merged:
        if cursor < left:
            gaps.append((cursor, left))
        cursor = max(cursor, right)
    if cursor < day_end:
        gaps.append((cursor, day_end))
    return gaps
