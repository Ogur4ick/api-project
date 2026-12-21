"""Доменные исключения и общий формат ошибки.

Слой services/ бросает только эти исключения: он ничего не знает про HTTP.
Единственный переход «исключение -> HTTP-ответ» живёт в app.main.
"""

from __future__ import annotations

from typing import Any


class DomainError(Exception):
    """Базовая ошибка домена. Наследники задают стабильный код и HTTP-статус."""

    code: str = "INTERNAL_ERROR"
    http_status: int = 500
    default_message: str = "Внутренняя ошибка сервиса"

    def __init__(
        self,
        message: str | None = None,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.details = details or []
        super().__init__(self.message)


class InvalidRequest(DomainError):
    code = "INVALID_REQUEST"
    http_status = 400
    default_message = "Недопустимый запрос"


class ValidationFailed(DomainError):
    code = "VALIDATION_ERROR"
    http_status = 422
    default_message = "Некорректные данные запроса"


class Unauthorized(DomainError):
    code = "UNAUTHORIZED"
    http_status = 401
    default_message = "Требуется авторизация"


class Forbidden(DomainError):
    code = "FORBIDDEN"
    http_status = 403
    default_message = "Недостаточно прав"


class NotFound(DomainError):
    code = "NOT_FOUND"
    http_status = 404
    default_message = "Объект не найден"


class Conflict(DomainError):
    code = "CONFLICT"
    http_status = 409
    default_message = "Действие конфликтует с текущим состоянием"


class SlotTaken(Conflict):
    code = "SLOT_TAKEN"
    default_message = "Это время уже занято"


class BookingLimitReached(Conflict):
    code = "BOOKING_LIMIT_REACHED"
    default_message = "Достигнут лимит активных броней"


class ResourceInactive(Conflict):
    code = "RESOURCE_INACTIVE"
    default_message = "Переговорная неактивна"


class IdempotencyMismatch(Conflict):
    code = "IDEMPOTENCY_MISMATCH"
    default_message = "Ключ идемпотентности уже использован с другим телом запроса"


class InvalidState(Conflict):
    code = "INVALID_STATE"
    default_message = "Переход статуса невозможен"


class SeriesConflict(Conflict):
    """Хотя бы одно вхождение серии пересекается с существующей бронью."""

    code = "SERIES_CONFLICT"
    default_message = "Часть вхождений серии пересекается с существующими бронями"


class SeriesDuplicate(Conflict):
    """У сотрудника уже есть активная серия с тем же расписанием."""

    code = "SERIES_DUPLICATE"
    default_message = "Активная серия с таким расписанием уже существует"


class SeriesEmpty(ValidationFailed):
    """В периоде серии не осталось ни одного рабочего дня."""

    code = "SERIES_EMPTY"
    default_message = "В выбранном периоде нет ни одного рабочего дня"


class SeriesTooLong(ValidationFailed):
    """Серия длиннее допустимого горизонта планирования."""

    code = "SERIES_TOO_LONG"
    default_message = "Слишком много вхождений в серии"


class NonWorkingDay(ValidationFailed):
    code = "NON_WORKING_DAY"
    default_message = "Выбранная дата — нерабочий день"


class InvalidCredentials(Unauthorized):
    code = "UNAUTHORIZED"
    default_message = "Неверный логин или пароль"


def detail(field: str, issue: str, message: str) -> dict[str, str]:
    """Элемент массива details в формате ErrorDetail из контракта."""
    return {"field": field, "issue": issue, "message": message}
