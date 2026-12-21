"""Движок, фабрика сессий и единица работы (unit of work).

Одна HTTP-операция = одна транзакция: сессия открывается в зависимости FastAPI,
коммитится после успешного возврата из роутера и откатывается при исключении.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        echo=settings.db_echo,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )


def init_engine(settings: Settings) -> AsyncEngine:
    global _engine, _session_factory
    _engine = create_engine(settings)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False, autoflush=False)
    return _engine


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("Движок не инициализирован: вызовите init_engine")
    return _session_factory


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Транзакция для фоновых сценариев вне HTTP-запроса."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


class UnitOfWork:
    """Тонкая обёртка над сессией: репозитории создаются от неё."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        # Импорт внутри метода, чтобы не было цикла модулей при импорте.
        from app.repositories.bookings import BookingRepository
        from app.repositories.idempotency import IdempotencyRepository
        from app.repositories.recurring import RecurringRepository
        from app.repositories.resources import ResourceRepository
        from app.repositories.users import UserRepository

        self.users = UserRepository(session)
        self.resources = ResourceRepository(session)
        self.bookings = BookingRepository(session)
        self.idempotency = IdempotencyRepository(session)
        self.recurring = RecurringRepository(session)

    async def flush(self) -> None:
        await self.session.flush()

    async def commit(self) -> None:
        await self.session.commit()


async def get_uow() -> AsyncIterator[UnitOfWork]:
    """Зависимость FastAPI: одна транзакция на запрос."""
    factory = get_session_factory()
    async with factory() as session:
        uow = UnitOfWork(session)
        try:
            yield uow
            await session.commit()
        except Exception:
            await session.rollback()
            raise
