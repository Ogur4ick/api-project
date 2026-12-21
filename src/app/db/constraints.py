"""Разбор ошибок ограничений PostgreSQL.

Названия ограничений и SQLSTATE — единственное, что сервис знает о схеме на
уровне исключений: остальное живёт в репозиториях.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

EXCLUSION_VIOLATION = "23P01"
UNIQUE_VIOLATION = "23505"


def _sqlstate(exc: IntegrityError) -> str | None:
    original = getattr(exc, "orig", None)
    state = getattr(original, "sqlstate", None)
    return str(state) if state else None


def is_overlap_violation(exc: IntegrityError) -> bool:
    """Нарушено исключающее ограничение `bookings_no_overlap`."""
    if _sqlstate(exc) == EXCLUSION_VIOLATION:
        return True
    return EXCLUSION_VIOLATION in str(getattr(exc, "orig", exc))


def is_unique_violation(exc: IntegrityError, *, index_name: str | None = None) -> bool:
    """Нарушен уникальный индекс; при желании проверяем его имя."""
    if _sqlstate(exc) != UNIQUE_VIOLATION and UNIQUE_VIOLATION not in str(
        getattr(exc, "orig", exc)
    ):
        return False
    if index_name is None:
        return True
    return index_name in str(getattr(exc, "orig", exc))
