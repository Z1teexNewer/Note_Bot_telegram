from collections.abc import Sequence
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Tag


class TagRepository:
    """Data access layer for user-scoped tags. Every query enforces user_id."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_by_user(self, user_id: uuid.UUID) -> list[Tag]:
        stmt = (
            select(Tag)
            .where(Tag.user_id == user_id)
            .order_by(func.lower(Tag.name).asc(), Tag.created_at.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def count_by_user(self, user_id: uuid.UUID) -> int:
        stmt = select(func.count(Tag.id)).where(Tag.user_id == user_id)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def get_by_id(self, user_id: uuid.UUID, tag_id: uuid.UUID) -> Tag | None:
        stmt = select(Tag).where(Tag.id == tag_id, Tag.user_id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_ids(
        self, user_id: uuid.UUID, tag_ids: Sequence[uuid.UUID]
    ) -> list[Tag]:
        if not tag_ids:
            return []
        stmt = select(Tag).where(Tag.user_id == user_id, Tag.id.in_(tag_ids))
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_name(self, user_id: uuid.UUID, name: str) -> Tag | None:
        stmt = select(Tag).where(
            Tag.user_id == user_id,
            func.lower(Tag.name) == name.lower(),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, user_id: uuid.UUID, name: str, color: str) -> Tag:
        tag = Tag(user_id=user_id, name=name, color=color)
        self._session.add(tag)
        await self._session.flush()
        return tag

    async def delete(self, user_id: uuid.UUID, tag_id: uuid.UUID) -> bool:
        stmt = delete(Tag).where(Tag.id == tag_id, Tag.user_id == user_id)
        result = await self._session.execute(stmt)
        return (result.rowcount or 0) > 0
