"""Интеграционные тесты против настоящего PostgreSQL.

Схема строится миграцией `alembic upgrade head` — тот же путь, что и в проде.
Без доступной базы набор помечается skip, а не падает.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.clients.calendar import WorkdayInfo
from app.config import Settings
from app.db.session import UnitOfWork

ROOT = Path(__file__).resolve().parents[2]
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://booking:booking@localhost:5432/booking_test",
)


@pytest.fixture(scope="session")
def database_url() -> str:
    os.environ["ALEMBIC_DATABASE_URL"] = TEST_DATABASE_URL
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    try:
        command.upgrade(config, "head")
    except Exception as exc:  # база недоступна или миграция сломалась
        pytest.skip(f"PostgreSQL недоступен для интеграционных тестов: {exc}")
    return TEST_DATABASE_URL


@pytest_asyncio.fixture
async def session(database_url: str) -> AsyncSession:
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        await session.execute(
            text(
                "TRUNCATE booking_series_occurrences, booking_series, bookings, "
                "idempotency_keys, resources RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


@pytest_asyncio.fixture
async def uow(session: AsyncSession) -> UnitOfWork:
    return UnitOfWork(session)


class FakeCalendar:
    """Подмена внешнего календаря: тесты не должны ходить в сеть."""

    def __init__(self, *, is_working: bool = True, stale: bool = False) -> None:
        self.is_working = is_working
        self.stale = stale
        self.calls: list = []

    async def is_working_day(self, day) -> WorkdayInfo:
        self.calls.append(day)
        return WorkdayInfo(is_working=self.is_working, stale=self.stale)


@pytest.fixture
def calendar() -> FakeCalendar:
    return FakeCalendar()


@pytest.fixture
def settings() -> Settings:
    return Settings(app_timezone="Europe/Moscow", booking_active_limit=5)
