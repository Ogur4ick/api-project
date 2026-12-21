"""Репозиторий пользователей."""

from __future__ import annotations

from sqlalchemy import BigInteger, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

# Пространство ключей для блокировок сценария бронирования.
BOOKING_LOCK_NAMESPACE = 0x0B00


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_username(self, username: str) -> User | None:
        result = await self._session.execute(select(User).where(User.username == username))
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: int) -> User | None:
        return await self._session.get(User, user_id)

    async def lock_user(self, user_id: int) -> None:
        """Транзакционная рекомендательная блокировка по сотруднику.

        Сериализует параллельные создания броней одного сотрудника, поэтому
        лимит активных броней нельзя обойти одновременными запросами.

        Почему advisory, а не SELECT ... FOR UPDATE по строке users: очередь
        ожидающих на строке неупорядочена, и несколько одновременных клиентов
        одного пользователя периодически ловят deadlock. Очередь advisory-локов
        FIFO, поэтому ожидание линейное. Ключ — (namespace, user_id), снимается
        автоматически при коммите или откате транзакции.
        """
        await self._session.execute(
            select(func.pg_advisory_xact_lock(literal(self._lock_key(user_id), BigInteger)))
        )

    @staticmethod
    def _lock_key(user_id: int) -> int:
        """Namespace в старших 32 битах: чужие advisory-локи не пересекаются."""
        return (BOOKING_LOCK_NAMESPACE << 32) | (user_id & 0xFFFFFFFF)
