from collections.abc import Sequence
from typing import Literal
import uuid

from sqlalchemy import desc, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Note, NoteStatus, NoteTag, Tag

MAX_PAGE_LIMIT = 100
DEFAULT_PAGE_LIMIT = 50


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class NoteRepository:
    """Data access layer for user-scoped notes. Every query enforces user_id."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
    ) -> Note | None:
        stmt = (
            select(Note)
            .where(Note.id == note_id, Note.user_id == user_id)
            .options(
                selectinload(Note.tags),
                selectinload(Note.photos),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_filter(
        self,
        user_id: uuid.UUID,
        *,
        status: NoteStatus = NoteStatus.ACTIVE,
        tag_ids: Sequence[uuid.UUID] = (),
        query: str | None = None,
        sort_order: Literal["desc", "asc"] = "desc",
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> list[Note]:
        safe_limit = max(1, min(limit, MAX_PAGE_LIMIT))
        safe_offset = max(0, offset)

        stmt = (
            select(Note)
            .where(Note.user_id == user_id, Note.status == status.value)
            .options(
                selectinload(Note.tags),
                selectinload(Note.photos),
            )
        )

        if tag_ids:
            unique_tag_ids = list(dict.fromkeys(tag_ids))
            tag_exists = exists(
                select(1).where(
                    NoteTag.note_id == Note.id,
                    NoteTag.tag_id.in_(unique_tag_ids),
                )
            )
            stmt = stmt.where(tag_exists)

        clean_query = query.strip() if query else ""
        order_clauses: list[object] = [
            Note.is_pinned.desc(),
            Note.pinned_at.desc().nulls_last(),
        ]

        if clean_query:
            ts_query = func.websearch_to_tsquery("russian", clean_query)
            like_pattern = f"%{_escape_like(clean_query)}%"
            stmt = stmt.where(
                or_(
                    Note.search_vector.op("@@")(ts_query),
                    Note.title.ilike(like_pattern, escape="\\"),
                    Note.content.ilike(like_pattern, escape="\\"),
                )
            )
            order_clauses.append(desc(func.ts_rank(Note.search_vector, ts_query)))

        if sort_order == "asc":
            order_clauses.extend([Note.created_at.asc(), Note.id.asc()])
        else:
            order_clauses.extend([Note.created_at.desc(), Note.id.desc()])

        stmt = stmt.order_by(*order_clauses).limit(safe_limit).offset(safe_offset)

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def count_by_filter(
        self,
        user_id: uuid.UUID,
        *,
        status: NoteStatus = NoteStatus.ACTIVE,
        tag_ids: Sequence[uuid.UUID] = (),
        query: str | None = None,
    ) -> int:
        stmt = select(func.count(Note.id)).where(
            Note.user_id == user_id,
            Note.status == status.value,
        )

        if tag_ids:
            unique_tag_ids = list(dict.fromkeys(tag_ids))
            stmt = stmt.where(
                exists(
                    select(1).where(
                        NoteTag.note_id == Note.id,
                        NoteTag.tag_id.in_(unique_tag_ids),
                    )
                )
            )

        clean_query = query.strip() if query else ""
        if clean_query:
            ts_query = func.websearch_to_tsquery("russian", clean_query)
            like_pattern = f"%{_escape_like(clean_query)}%"
            stmt = stmt.where(
                or_(
                    Note.search_vector.op("@@")(ts_query),
                    Note.title.ilike(like_pattern, escape="\\"),
                    Note.content.ilike(like_pattern, escape="\\"),
                )
            )

        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        title: str | None,
        content: str | None,
        tags: Sequence[Tag],
    ) -> Note:
        note = Note(
            user_id=user_id,
            title=title,
            content=content,
            status=NoteStatus.ACTIVE.value,
            is_pinned=False,
        )
        note.tags = list(tags)
        self._session.add(note)
        await self._session.flush()
        return note

    async def delete(self, note: Note) -> None:
        await self._session.delete(note)
        await self._session.flush()
