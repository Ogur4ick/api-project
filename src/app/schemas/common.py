"""Общие схемы: пагинация и формат ошибки из контракта."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Pagination(BaseModel):
    total: int = Field(ge=0)
    limit: int
    offset: int
    has_more: bool


class ErrorDetail(BaseModel):
    field: str
    issue: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class HealthResponse(BaseModel):
    status: str = "ok"


def error_response_model() -> dict:
    """Заготовка для responses={...} в роутерах."""
    return {"model": ErrorResponse}


class StrictModel(BaseModel):
    """Базовая схема: лишние поля игнорируются, ORM-объекты читаются напрямую."""

    model_config = ConfigDict(from_attributes=True, extra="ignore")
