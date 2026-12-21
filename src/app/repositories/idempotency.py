"""Репозиторий ключей идемпотентности."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.idempotency import IdempotencyKey


class IdempotencyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def try_acquire(
        self, *, key: UUID, user_id: int, request_hash: str
    ) -> tuple[IdempotencyKey | None, IdempotencyKey | None]:
        """Пытается занять ключ.

        Возвращает (созданная_строка, существующая_строка).
        Если ключ уже есть, вставка не происходит, а SELECT ждёт коммита
        конкурирующей транзакции — поэтому второй запрос увидит booking_id.
        """
        statement = (
            pg_insert(IdempotencyKey)
            .values(key=key, user_id=user_id, request_hash=request_hash)
            .on_conflict_do_nothing(index_elements=[IdempotencyKey.key])
            .returning(IdempotencyKey.key)
        )
        inserted = await self._session.scalar(statement)
        if inserted is not None:
            return await self.get(key), None
        return None, await self.get(key)

    async def get(self, key: UUID) -> IdempotencyKey | None:
        result = await self._session.execute(
            select(IdempotencyKey).where(IdempotencyKey.key == key)
        )
        return result.scalar_one_or_none()

    async def attach_booking(self, record: IdempotencyKey, booking_id: int) -> None:
        record.booking_id = booking_id
        await self._session.flush()
