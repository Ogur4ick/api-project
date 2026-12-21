"""Схемы расширения «Повторяющиеся брони».

Запрос и ответ разделены: клиент задаёт правило (якорь, длительность, границу,
частоту), сервер возвращает id, статус и список вхождений. Валидация якоря и
длительности переиспользует правила ядра — CreateBookingRequest, — чтобы
`starts_at` в серии подчинялся тем же ограничениям, что и обычная бронь.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from enum import Enum

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.config import get_settings
from app.schemas.bookings import BookingStatusValue, CreateBookingRequest
from app.schemas.common import Pagination


class SeriesStatusValue(str, Enum):
    ACTIVE = "active"
    CANCELLED = "cancelled"


class FrequencyValue(str, Enum):
    WEEKLY = "weekly"
    BIWEEKLY = "biweekly"


def _local(moment: datetime) -> datetime:
    return moment.astimezone(get_settings().timezone)


class CreateRecurringBookingRequest(CreateBookingRequest):
    """Правило серии: первое вхождение, длительность, граница и частота.

    `starts_at` — не «когда-нибудь», а именно первое вхождение: его день недели
    и местное время становятся расписанием. Поэтому все проверки ядра
    (кратность 15 минутам, будущее, длительность 15 минут — 8 часов)
    действуют и здесь.
    """

    until: date = Field(description="Последняя возможная дата серии, включительно")
    frequency: FrequencyValue = Field(
        default=FrequencyValue.WEEKLY, description="weekly — каждую неделю, biweekly — раз в две"
    )

    @model_validator(mode="after")
    def _single_local_day(self) -> CreateRecurringBookingRequest:
        """Вхождение не должно переходить через полночь.

        Серия хранит локальное время начала и конца, а не длительность, поэтому
        переход через полночь выразить нельзя — и молча создавать бронь
        «10:00–02:00» было бы неверно.
        """
        zone = get_settings().timezone
        if self.starts_at.astimezone(zone).date() != self.ends_at.astimezone(zone).date():
            raise PydanticCustomError(
                "business_rule", "Вхождение серии не может переходить через полночь"
            )
        return self

    @field_validator("until")
    @classmethod
    def _validate_until(cls, value: date, info: ValidationInfo) -> date:
        starts_at = info.data.get("starts_at")
        if starts_at is None:
            return value
        anchor = _local(starts_at).date()
        if value < anchor:
            raise PydanticCustomError(
                "business_rule",
                "Граница серии не может быть раньше первого вхождения",
            )
        settings = get_settings()
        horizon = settings.recurring_horizon_days
        if (value - anchor).days > horizon:
            raise PydanticCustomError(
                "business_rule",
                "Горизонт планирования серии — не больше {days} дней",
                {"days": horizon},
            )
        return value


class RecurringOccurrence(BaseModel):
    """Одна встреча серии — это обычная бронь ядра, показанная кратко."""

    model_config = ConfigDict(from_attributes=True)

    booking_id: int
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    status: BookingStatusValue

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _normalise(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


class RecurringBookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    resource_id: int
    user_id: int
    weekday: int
    weekday_name: str
    local_start_time: time
    local_end_time: time
    frequency: FrequencyValue
    valid_from: date
    valid_until: date
    status: SeriesStatusValue
    comment: str | None = None
    occurrences_total: int = 0
    created_at: AwareDatetime

    @field_validator("created_at")
    @classmethod
    def _normalise(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


class RecurringBookingDetail(RecurringBookingResponse):
    """Карточка серии: правило плюс все вхождения и пропущенные нерабочие дни."""

    occurrences: list[RecurringOccurrence] = Field(default_factory=list)
    skipped_dates: list[date] = Field(default_factory=list)


class RecurringBookingList(BaseModel):
    data: list[RecurringBookingResponse]
    pagination: Pagination
