"""Состояние идемпотентности создания брони."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TZDateTime


class IdempotencyKey(Base):
    """Строка на одну логическую попытку клиента.

    Ключ — первичный ключ, поэтому два одновременных запроса с одним ключом
    сериализуются на уровне базы: второй ждёт коммита первого и видит его
    booking_id.
    """

    __tablename__ = "idempotency_keys"

    key: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    booking_id: Mapped[int | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        TZDateTime(), nullable=False, server_default=func.now()
    )
