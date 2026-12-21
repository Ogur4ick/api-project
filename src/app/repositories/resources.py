"""Репозиторий переговорных."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.resource import Resource


class ResourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, resource_id: int) -> Resource | None:
        return await self._session.get(Resource, resource_id)

    async def add(self, resource: Resource) -> Resource:
        self._session.add(resource)
        await self._session.flush()
        return resource

    def _filters(self, is_active: bool | None) -> list:
        if is_active is None:
            return []
        return [Resource.is_active.is_(is_active)]

    async def list(
        self, *, is_active: bool | None, limit: int, offset: int
    ) -> tuple[list[Resource], int]:
        filters = self._filters(is_active)
        total = await self._session.scalar(
            select(func.count()).select_from(Resource).where(*filters)
        )
        result = await self._session.execute(
            select(Resource).where(*filters).order_by(Resource.id).limit(limit).offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)
