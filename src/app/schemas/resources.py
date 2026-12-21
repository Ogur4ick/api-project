"""Схемы переговорных."""

from __future__ import annotations

import datetime as dt

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.schemas.common import Pagination


class CreateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=120)
    capacity: int = Field(ge=1, le=500)
    is_active: bool = True


class ResourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    capacity: int
    is_active: bool
    created_at: AwareDatetime


class ResourceListResponse(BaseModel):
    data: list[ResourceResponse]
    pagination: Pagination


class AvailabilitySlot(BaseModel):
    starts_at: AwareDatetime
    ends_at: AwareDatetime


class AvailabilityResponse(BaseModel):
    resource_id: int
    date: dt.date
    slots: list[AvailabilitySlot]
