from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import new_uuid7
from app.db.models import NotePhoto
from app.storage.media_storage import MediaStorage, MediaVariant


@lru_cache(maxsize=1)
def get_default_media_storage() -> MediaStorage:
    settings = get_settings()
    return MediaStorage(
        media_root=settings.media_root_path,
        signing_secret=settings.media_signing_secret,
        max_size_bytes=settings.max_photo_size_bytes,
        url_ttl_seconds=settings.media_url_ttl_seconds,
    )


class MediaService:
    """Hybrid photo service: local WebP files + optional Telegram file_id metadata."""

    def __init__(
        self,
        session: AsyncSession,
        storage: MediaStorage | None = None,
    ) -> None:
        self._session = session
        self._storage = storage or get_default_media_storage()

    @property
    def storage(self) -> MediaStorage:
        return self._storage

    async def save_note_photo(
        self,
        *,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        raw_bytes: bytes,
        position: int,
        telegram_file_id: str | None = None,
        telegram_file_unique_id: str | None = None,
    ) -> NotePhoto:
        photo_id = new_uuid7()
        stored = await self._storage.save_photo(
            user_id=user_id,
            note_id=note_id,
            photo_id=photo_id,
            raw_bytes=raw_bytes,
        )

        photo = NotePhoto(
            id=photo_id,
            note_id=note_id,
            user_id=user_id,
            position=position,
            local_path=stored.local_path,
            thumb_path=stored.thumb_path,
            telegram_file_id=telegram_file_id,
            telegram_file_unique_id=telegram_file_unique_id,
            width=stored.width,
            height=stored.height,
            size_bytes=stored.size_bytes,
            mime_type=stored.mime_type,
        )
        self._session.add(photo)
        try:
            await self._session.flush()
        except Exception:
            self._storage.delete_files((stored.local_path, stored.thumb_path))
            raise

        return photo

    async def get_owned_photo(
        self, user_id: uuid.UUID, photo_id: uuid.UUID
    ) -> NotePhoto | None:
        stmt = select(NotePhoto).where(
            NotePhoto.id == photo_id,
            NotePhoto.user_id == user_id,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    def build_signed_urls(self, photo: NotePhoto) -> dict[str, str]:
        return {
            "thumb_url": self._storage.sign_media_url(
                photo_id=photo.id,
                user_id=photo.user_id,
                variant="thumb",
            ),
            "full_url": self._storage.sign_media_url(
                photo_id=photo.id,
                user_id=photo.user_id,
                variant="full",
            ),
        }

    def resolve_photo_file(self, photo: NotePhoto, variant: MediaVariant) -> Path:
        rel_path = photo.thumb_path if variant == "thumb" else photo.local_path
        return self._storage.resolve_safe_path(rel_path)

    def delete_photo_files_from_disk(self, photos: Sequence[NotePhoto]) -> None:
        paths: list[str] = []
        for photo in photos:
            paths.append(photo.local_path)
            paths.append(photo.thumb_path)
        self._storage.delete_files(paths)
