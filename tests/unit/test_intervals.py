"""Полуинтервальная арифметика: именно здесь ломается «>= вместо >»."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain.intervals import free_gaps, is_aligned, overlaps

UTC = timezone.utc


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 9, 1, hour, minute, tzinfo=UTC)


def test_adjacent_intervals_do_not_overlap():
    # Тест ловит ошибку «конец одной брони считается началом пересечения».
    assert overlaps(at(10), at(11), at(11), at(12)) is False


def test_contained_interval_overlaps():
    assert overlaps(at(10), at(12), at(10, 30), at(11)) is True


def test_shared_start_overlaps():
    assert overlaps(at(10), at(11), at(10), at(10, 15)) is True


def test_is_aligned_requires_zero_seconds():
    assert is_aligned(at(10, 15), 15) is True
    assert is_aligned(at(10, 7), 15) is False
    moment = at(10, 0) + timedelta(seconds=30)
    assert is_aligned(moment, 15) is False


def test_free_gaps_excludes_busy_interval():
    day_start, day_end = at(0), at(23, 59) + timedelta(minutes=1)
    gaps = free_gaps(day_start, day_end, [(at(10), at(11))])
    assert gaps == [(day_start, at(10)), (at(11), day_end)]


def test_free_gaps_merges_overlapping_and_touching_blocks():
    day_start, day_end = at(0), at(23, 59) + timedelta(minutes=1)
    gaps = free_gaps(
        day_start,
        day_end,
        [(at(10), at(11)), (at(10, 30), at(12)), (at(12), at(13))],
    )
    assert gaps == [(day_start, at(10)), (at(13), day_end)]


def test_free_gaps_clips_booking_outside_the_day():
    day_start, day_end = at(9), at(18)
    gaps = free_gaps(day_start, day_end, [(at(8), at(10))])
    assert gaps == [(at(10), day_end)]


@pytest.mark.parametrize("step", [5, 15, 30, 60])
def test_is_aligned_supports_any_step(step: int):
    assert is_aligned(at(9, 30), step) is (30 % step == 0)
