"""Генерация дат серии: чистые функции, без БД и сети."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.domain.recurrence import occurrence_dates, step_days, weekday_name

TUESDAY = date(2027, 1, 5)


def test_weekly_keeps_the_same_weekday():
    dates = occurrence_dates(anchor=TUESDAY, until=TUESDAY + timedelta(weeks=3), frequency="weekly")
    assert dates == [TUESDAY + timedelta(weeks=index) for index in range(4)]
    assert {day.weekday() for day in dates} == {1}


def test_biweekly_step_is_fourteen_days():
    dates = occurrence_dates(
        anchor=TUESDAY, until=TUESDAY + timedelta(weeks=4), frequency="biweekly"
    )
    assert dates == [TUESDAY, TUESDAY + timedelta(weeks=2), TUESDAY + timedelta(weeks=4)]
    assert step_days("biweekly") == 14


def test_until_is_inclusive():
    assert occurrence_dates(anchor=TUESDAY, until=TUESDAY, frequency="weekly") == [TUESDAY]


def test_until_before_anchor_gives_empty_list():
    assert (
        occurrence_dates(anchor=TUESDAY, until=TUESDAY - timedelta(days=1), frequency="weekly")
        == []
    )


def test_month_and_year_boundaries_are_handled():
    anchor = date(2026, 12, 29)
    dates = occurrence_dates(anchor=anchor, until=date(2027, 1, 26), frequency="weekly")
    assert dates == [
        date(2026, 12, 29),
        date(2027, 1, 5),
        date(2027, 1, 12),
        date(2027, 1, 19),
        date(2027, 1, 26),
    ]


def test_unknown_frequency_raises():
    with pytest.raises(KeyError):
        step_days("monthly")


def test_weekday_names_are_russian():
    assert weekday_name(0) == "понедельник"
    assert weekday_name(1) == "вторник"
    assert weekday_name(6) == "воскресенье"
