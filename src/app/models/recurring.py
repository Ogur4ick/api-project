"""Серия повторяющихся броней и её вхождения.

Расширение хранит своё состояние в отдельных таблицах: `booking_series`
описывает правило, `booking_series_occurrences` связывает правило с обычными
бронями ядра. Таблица `bookings` не меняется, поэтому контракт ядра остаётся
нетронутым, а каждая встреча серии — обычная бронь, которую видно в
`GET /bookings` и можно отменить отдельно.
"""

from __future__ import annotations

from datetime import date, datetime, time
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TZDateTime


class SeriesStatus(str, Enum):
    ACTIVE = "active"
    CANCELLED = "cancelled"

    @classmethod
    def allowed(cls) -> tuple[str, ...]:
        return (cls.ACTIVE.value, cls.CANCELLED.value)


class RecurringFrequency(str, Enum):
    WEEKLY = "weekly"
    BIWEEKLY = "biweekly"

    @classmethod
    def allowed(cls) -> tuple[str, ...]:
        return (cls.WEEKLY.value, cls.BIWEEKLY.value)


class BookingSeries(Base):
    __tablename__ = "booking_series"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_booking_series_weekday"),
        CheckConstraint("valid_until >= valid_from", name="ck_booking_series_period"),
        CheckConstraint("local_end_time > local_start_time", name="ck_booking_series_time"),
        CheckConstraint("status IN ('active', 'cancelled')", name="ck_booking_series_status"),
        CheckConstraint("frequency IN ('weekly', 'biweekly')", name="ck_booking_series_frequency"),
        Index("ix_booking_series_user_id_created_at", "user_id", "created_at"),
        Index("ix_booking_series_resource_id_weekday", "resource_id", "weekday"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    resource_id: Mapped[int] = mapped_column(
        ForeignKey("resources.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # День недели якоря и локальное время — то, что делает серию повторяющейся.
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    local_start_time: Mapped[time] = mapped_column(Time(), nullable=False)
    local_end_time: Mapped[time] = mapped_column(Time(), nullable=False)
    frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date(), nullable=False)
    valid_until: Mapped[date] = mapped_column(Date(), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SeriesStatus.ACTIVE.value
    )
    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Нерабочие дни, которые расписание пропустило: их видно в карточке серии,
    # поэтому список хранится в БД, а не пересчитывается на каждый запрос.
    skipped_dates: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime(), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class BookingSeriesOccurrence(Base):
    __tablename__ = "booking_series_occurrences"
    __table_args__ = (
        UniqueConstraint("series_id", "occurs_on", name="uq_booking_series_occurrence"),
        Index("ix_booking_series_occurrences_booking_id", "booking_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("booking_series.id", ondelete="CASCADE"), nullable=False
    )
    booking_id: Mapped[int] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    occurs_on: Mapped[date] = mapped_column(Date(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime(), nullable=False, server_default=func.now()
    )
