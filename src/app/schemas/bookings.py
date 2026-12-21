"""Схемы броней: валидация относится к бизнес-правилам из брифа."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
)
from pydantic_core import PydanticCustomError

from app.config import get_settings
from app.domain.intervals import duration_of, is_aligned
from app.schemas.common import Pagination


class BookingStatusValue(str, Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


def _to_utc(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc)


class CreateBookingRequest(BaseModel):
    """Клиент задаёт только то, что описано в контракте.

    id, user_id, status и calendar_data_stale приходят от сервера: лишние поля
    игнорируются (extra="ignore"), поэтому подменить их нельзя.
    """

    model_config = ConfigDict(extra="ignore")

    resource_id: int = Field(ge=1)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    comment: str | None = Field(default=None, max_length=500)

    @field_validator("starts_at")
    @classmethod
    def _validate_starts_at(cls, value: datetime) -> datetime:
        settings = get_settings()
        local = value.astimezone(settings.timezone)
        if not is_aligned(local, settings.booking_slot_step_minutes):
            raise PydanticCustomError(
                "business_rule",
                "Начало брони должно быть кратно {step} минутам",
                {"step": settings.booking_slot_step_minutes},
            )
        if _to_utc(value) <= datetime.now(timezone.utc):
            raise PydanticCustomError("business_rule", "Начало брони должно быть в будущем")
        return value

    @field_validator("ends_at")
    @classmethod
    def _validate_ends_at(cls, value: datetime, info: ValidationInfo) -> datetime:
        starts_at = info.data.get("starts_at")
        if starts_at is None:
            return value
        if _to_utc(value) <= _to_utc(starts_at):
            raise PydanticCustomError("business_rule", "Окончание брони должно быть позже начала")
        settings = get_settings()
        length = duration_of(_to_utc(starts_at), _to_utc(value))
        minimum = settings.booking_min_duration_minutes
        maximum = settings.booking_max_duration_hours * 60
        if length.total_seconds() < minimum * 60:
            raise PydanticCustomError(
                "business_rule",
                "Длительность брони не может быть меньше {minutes} минут",
                {"minutes": minimum},
            )
        if length.total_seconds() > maximum * 60:
            raise PydanticCustomError(
                "business_rule",
                "Длительность брони не может превышать {hours} часов",
                {"hours": settings.booking_max_duration_hours},
            )
        return value


class BookingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    resource_id: int
    user_id: int
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    status: BookingStatusValue
    comment: str | None = None
    created_at: AwareDatetime
    calendar_data_stale: bool = False

    @field_validator("starts_at", "ends_at", "created_at")
    @classmethod
    def _normalise(cls, value: datetime) -> datetime:
        """Все отметки времени отдаём в UTC — ответ не зависит от таймзоны БД."""
        return _to_utc(value)


class BookingListResponse(BaseModel):
    data: list[BookingResponse]
    pagination: Pagination
