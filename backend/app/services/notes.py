from collections.abc import Sequence
from dataclasses import dataclass
import logging
from typing import Literal
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utc_now
from app.db.models import Note, NoteStatus, Tag
from app.repositories.notes import DEFAULT_PAGE_LIMIT, NoteRepository
from app.repositories.tags import TagRepository
from app.services.media import MediaService
from app.storage.media_storage import MediaStorage

logger = logging.getLogger("note_bot.services.notes")

MAX_TITLE_LENGTH = 255


class _UnsetType:
    pass


UNSET = _UnsetType()


class NoteError(ValueError):
    """Base domain error for note operations."""


class NoteValidationError(NoteError):
    """Raised when note data or state transition violates business rules."""


class NoteNotFoundError(NoteError):
    """Raised when a note or photo does not exist for the current user."""


class ForeignTagError(NoteError):
    """Raised when a user tries to attach a non-existent or foreign tag."""


@dataclass(frozen=True, slots=True)
class PhotoInput:
    raw_bytes: bytes
    telegram_file_id: str | None = None
    telegram_file_unique_id: str | None = None


@dataclass(frozen=True, slots=True)
class NoteFilter:
    status: NoteStatus = NoteStatus.ACTIVE
    tag_ids: Sequence[uuid.UUID] = ()
    query: str | None = None
    sort_order: Literal["desc", "asc"] = "desc"
    limit: int = DEFAULT_PAGE_LIMIT
    offset: int = 0


def _normalize_optional_text(
    raw: str | None,
    *,
    max_length: int | None = None,
    field_label: str = "Поле",
) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if max_length is not None and len(cleaned) > max_length:
        raise NoteValidationError(
            f"{field_label} не может быть длиннее {max_length} символов."
        )
    return cleaned


class NoteService:
    def __init__(
        self,
        session: AsyncSession,
        media_storage: MediaStorage | None = None,
    ) -> None:
        self._session = session
        self._notes = NoteRepository(session)
        self._tags = TagRepository(session)
        self._media = MediaService(session, storage=media_storage)

    @property
    def media_service(self) -> MediaService:
        return self._media

    async def _resolve_owned_tags(
        self,
        user_id: uuid.UUID,
        tag_ids: Sequence[uuid.UUID],
    ) -> list[Tag]:
        if not tag_ids:
            return []
        unique_ids = list(dict.fromkeys(tag_ids))
        tags = await self._tags.get_by_ids(user_id, unique_ids)
        if len(tags) != len(unique_ids):
            raise ForeignTagError("Один или несколько выбранных тегов недоступны.")
        return tags

    async def _get_owned_note_or_raise(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
    ) -> Note:
        note = await self._notes.get_by_id(user_id, note_id)
        if note is None:
            raise NoteNotFoundError("Заметка не найдена.")
        return note

    def _safe_cleanup_disk_paths(self, paths: Sequence[str]) -> None:
        if not paths:
            return
        try:
            self._media.storage.delete_files(paths)
        except OSError:
            logger.warning(
                "Failed to delete media files after DB commit: %s",
                paths,
                exc_info=True,
            )

    async def create_note(
        self,
        user_id: uuid.UUID,
        *,
        title: str | None = None,
        content: str | None = None,
        tag_ids: Sequence[uuid.UUID] = (),
        photos: Sequence[PhotoInput] = (),
    ) -> Note:
        clean_title = _normalize_optional_text(
            title, max_length=MAX_TITLE_LENGTH, field_label="Название"
        )
        clean_content = _normalize_optional_text(content, field_label="Описание")

        if clean_title is None and clean_content is None and not photos:
            raise NoteValidationError(
                "Нельзя создать пустую заметку: добавьте фото, название или описание."
            )

        tags = await self._resolve_owned_tags(user_id, tag_ids)
        created_paths: list[str] = []

        try:
            note = await self._notes.create(
                user_id=user_id,
                title=clean_title,
                content=clean_content,
                tags=tags,
            )
            for position, photo_input in enumerate(photos):
                saved = await self._media.save_note_photo(
                    user_id=user_id,
                    note_id=note.id,
                    raw_bytes=photo_input.raw_bytes,
                    position=position,
                    telegram_file_id=photo_input.telegram_file_id,
                    telegram_file_unique_id=photo_input.telegram_file_unique_id,
                )
                created_paths.extend((saved.local_path, saved.thumb_path))

            await self._session.commit()
        except Exception:
            await self._session.rollback()
            self._safe_cleanup_disk_paths(created_paths)
            raise

        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def get_note(self, user_id: uuid.UUID, note_id: uuid.UUID) -> Note:
        return await self._get_owned_note_or_raise(user_id, note_id)

    async def list_notes(
        self,
        user_id: uuid.UUID,
        filters: NoteFilter | None = None,
    ) -> list[Note]:
        f = filters or NoteFilter()
        return await self._notes.list_by_filter(
            user_id,
            status=f.status,
            tag_ids=f.tag_ids,
            query=f.query,
            sort_order=f.sort_order,
            limit=f.limit,
            offset=f.offset,
        )

    async def count_notes(
        self,
        user_id: uuid.UUID,
        filters: NoteFilter | None = None,
    ) -> int:
        f = filters or NoteFilter()
        return await self._notes.count_by_filter(
            user_id,
            status=f.status,
            tag_ids=f.tag_ids,
            query=f.query,
        )

    async def update_note(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        *,
        title: str | None | _UnsetType = UNSET,
        content: str | None | _UnsetType = UNSET,
        tag_ids: Sequence[uuid.UUID] | _UnsetType = UNSET,
    ) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)

        new_title = (
            note.title
            if isinstance(title, _UnsetType)
            else _normalize_optional_text(
                title, max_length=MAX_TITLE_LENGTH, field_label="Название"
            )
        )
        new_content = (
            note.content
            if isinstance(content, _UnsetType)
            else _normalize_optional_text(content, field_label="Описание")
        )

        if new_title is None and new_content is None and not note.photos:
            raise NoteValidationError(
                "Заметка не может оставаться полностью пустой."
            )

        if not isinstance(tag_ids, _UnsetType):
            note.tags = await self._resolve_owned_tags(user_id, tag_ids)

        note.title = new_title
        note.content = new_content
        note.updated_at = utc_now()

        await self._session.commit()
        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def toggle_tag(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        tag_id: uuid.UUID,
    ) -> tuple[Note, bool]:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        tag = await self._tags.get_by_id(user_id, tag_id)
        if tag is None:
            raise ForeignTagError("Тег не найден.")

        existing_ids = {t.id for t in note.tags}
        if tag.id in existing_ids:
            note.tags = [t for t in note.tags if t.id != tag.id]
            attached = False
        else:
            note.tags.append(tag)
            attached = True

        note.updated_at = utc_now()
        await self._session.commit()
        self._session.expire(note)
        refreshed = await self._get_owned_note_or_raise(user_id, note_id)
        return refreshed, attached

    async def add_photos(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        photos: Sequence[PhotoInput],
    ) -> Note:
        if not photos:
            return await self._get_owned_note_or_raise(user_id, note_id)

        note = await self._get_owned_note_or_raise(user_id, note_id)
        start_pos = (max((p.position for p in note.photos), default=-1)) + 1
        created_paths: list[str] = []

        try:
            for idx, photo_input in enumerate(photos):
                saved = await self._media.save_note_photo(
                    user_id=user_id,
                    note_id=note.id,
                    raw_bytes=photo_input.raw_bytes,
                    position=start_pos + idx,
                    telegram_file_id=photo_input.telegram_file_id,
                    telegram_file_unique_id=photo_input.telegram_file_unique_id,
                )
                created_paths.extend((saved.local_path, saved.thumb_path))

            note.updated_at = utc_now()
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            self._safe_cleanup_disk_paths(created_paths)
            raise

        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def remove_photo(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        photo_id: uuid.UUID,
    ) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        target = next((p for p in note.photos if p.id == photo_id), None)
        if target is None:
            raise NoteNotFoundError("Фотография не найдена.")

        if len(note.photos) == 1 and note.title is None and note.content is None:
            raise NoteValidationError(
                "Нельзя удалить последнее фото из заметки без названия и описания."
            )

        paths_to_delete = [target.local_path, target.thumb_path]
        remaining = [p for p in note.photos if p.id != photo_id]

        await self._session.delete(target)
        for new_pos, photo in enumerate(remaining):
            photo.position = new_pos

        note.updated_at = utc_now()
        await self._session.commit()

        # Удаляем файлы с диска строго после успешного коммита в PostgreSQL
        self._safe_cleanup_disk_paths(paths_to_delete)

        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def reorder_photos(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        ordered_photo_ids: Sequence[uuid.UUID],
    ) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        photo_map = {p.id: p for p in note.photos}

        if len(ordered_photo_ids) != len(photo_map) or set(ordered_photo_ids) != set(
            photo_map.keys()
        ):
            raise NoteValidationError(
                "Список фотографий для сортировки должен содержать все фото заметки без дублей."
            )

        for new_pos, photo_id in enumerate(ordered_photo_ids):
            photo_map[photo_id].position = new_pos

        note.updated_at = utc_now()
        await self._session.commit()
        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def set_pinned(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        pinned: bool,
    ) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        if pinned and note.status != NoteStatus.ACTIVE.value:
            raise NoteValidationError(
                "Закреплять можно только активные заметки."
            )

        note.is_pinned = pinned
        note.pinned_at = utc_now() if pinned else None
        note.updated_at = utc_now()
        await self._session.commit()
        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def archive_note(self, user_id: uuid.UUID, note_id: uuid.UUID) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        note.status = NoteStatus.ARCHIVED.value
        note.is_pinned = False
        note.pinned_at = None
        note.trashed_at = None
        note.updated_at = utc_now()
        await self._session.commit()
        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def trash_note(self, user_id: uuid.UUID, note_id: uuid.UUID) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        now = utc_now()
        note.status = NoteStatus.TRASHED.value
        note.is_pinned = False
        note.pinned_at = None
        note.trashed_at = now
        note.updated_at = now
        await self._session.commit()
        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def restore_note(self, user_id: uuid.UUID, note_id: uuid.UUID) -> Note:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        note.status = NoteStatus.ACTIVE.value
        note.trashed_at = None
        note.updated_at = utc_now()
        await self._session.commit()
        created_note_id = note.id
        self._session.expire(note)
        return await self._get_owned_note_or_raise(user_id, created_note_id)

    async def purge_note(self, user_id: uuid.UUID, note_id: uuid.UUID) -> None:
        note = await self._get_owned_note_or_raise(user_id, note_id)
        paths_to_delete: list[str] = []
        for photo in note.photos:
            paths_to_delete.append(photo.local_path)
            paths_to_delete.append(photo.thumb_path)

        await self._notes.delete(note)
        await self._session.commit()

        # Удаляем файлы с диска строго после успешного коммита в PostgreSQL
        self._safe_cleanup_disk_paths(paths_to_delete)
