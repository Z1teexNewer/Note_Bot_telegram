import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
import hashlib
import hmac
from io import BytesIO
from pathlib import Path
import time
from typing import Literal
import uuid

from PIL import Image, ImageOps, UnidentifiedImageError

FULL_MAX_SIDE = 1920
FULL_WEBP_QUALITY = 85
THUMB_MAX_WIDTH = 480
THUMB_WEBP_QUALITY = 78

# Защита от decompression bomb (40 млн пикселей)
Image.MAX_IMAGE_PIXELS = 40_000_000

MediaVariant = Literal["full", "thumb"]


class MediaStorageError(Exception):
    """Base error for media storage operations."""


class InvalidImageError(MediaStorageError):
    """Raised when uploaded bytes are empty, too large, or not a valid image."""


class MediaPathError(MediaStorageError):
    """Raised on path traversal or invalid storage path."""


@dataclass(frozen=True, slots=True)
class StoredPhotoFiles:
    local_path: str
    thumb_path: str
    width: int
    height: int
    size_bytes: int
    mime_type: str = "image/webp"


class MediaStorage:
    """Local disk WebP storage + HMAC-SHA256 signed URL generator/validator."""

    def __init__(
        self,
        *,
        media_root: Path,
        signing_secret: str,
        max_size_bytes: int,
        url_ttl_seconds: int = 1200,
    ) -> None:
        self._media_root = media_root.resolve()
        self._signing_secret = signing_secret.encode("utf-8")
        self._max_size_bytes = max_size_bytes
        self._url_ttl_seconds = url_ttl_seconds

    @property
    def media_root(self) -> Path:
        return self._media_root

    def _process_and_write_sync(
        self,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        photo_id: uuid.UUID,
        raw_bytes: bytes,
    ) -> StoredPhotoFiles:
        if not raw_bytes:
            raise InvalidImageError("Пустой файл изображения.")
        if len(raw_bytes) > self._max_size_bytes:
            max_mb = self._max_size_bytes // (1024 * 1024)
            raise InvalidImageError(f"Файл превышает лимит {max_mb} МБ.")

        try:
            with Image.open(BytesIO(raw_bytes)) as opened:
                opened.load()
                transposed = ImageOps.exif_transpose(opened)
                if transposed.mode in ("RGBA", "LA") or (
                    transposed.mode == "P" and "transparency" in transposed.info
                ):
                    base_img = transposed.convert("RGBA")
                else:
                    base_img = transposed.convert("RGB")
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
            raise InvalidImageError("Некорректный или повреждённый файл изображения.") from exc

        rel_dir = Path(str(user_id)) / str(note_id)
        abs_dir = self.resolve_safe_path(rel_dir.as_posix())
        abs_dir.mkdir(parents=True, exist_ok=True)

        full_rel = (rel_dir / f"{photo_id}_full.webp").as_posix()
        thumb_rel = (rel_dir / f"{photo_id}_thumb.webp").as_posix()
        full_abs = self.resolve_safe_path(full_rel)
        thumb_abs = self.resolve_safe_path(thumb_rel)

        full_img = base_img.copy()
        full_img.thumbnail((FULL_MAX_SIDE, FULL_MAX_SIDE), Image.Resampling.LANCZOS)
        width, height = full_img.size

        thumb_img = full_img.copy()
        if thumb_img.width > THUMB_MAX_WIDTH:
            ratio = THUMB_MAX_WIDTH / thumb_img.width
            thumb_height = max(1, round(thumb_img.height * ratio))
            thumb_img = thumb_img.resize(
                (THUMB_MAX_WIDTH, thumb_height),
                Image.Resampling.LANCZOS,
            )

        try:
            # Пересохранение в WebP без передачи EXIF автоматически удаляет GPS/камеру
            full_img.save(full_abs, format="WEBP", quality=FULL_WEBP_QUALITY, method=4)
            thumb_img.save(thumb_abs, format="WEBP", quality=THUMB_WEBP_QUALITY, method=4)
            size_bytes = full_abs.stat().st_size
        except OSError as exc:
            full_abs.unlink(missing_ok=True)
            thumb_abs.unlink(missing_ok=True)
            raise MediaStorageError("Не удалось сохранить изображение на диск.") from exc

        return StoredPhotoFiles(
            local_path=full_rel,
            thumb_path=thumb_rel,
            width=width,
            height=height,
            size_bytes=size_bytes,
            mime_type="image/webp",
        )

    async def save_photo(
        self,
        *,
        user_id: uuid.UUID,
        note_id: uuid.UUID,
        photo_id: uuid.UUID,
        raw_bytes: bytes,
    ) -> StoredPhotoFiles:
        return await asyncio.to_thread(
            self._process_and_write_sync,
            user_id,
            note_id,
            photo_id,
            raw_bytes,
        )

    def resolve_safe_path(self, relative_path: str) -> Path:
        if not relative_path or Path(relative_path).is_absolute():
            raise MediaPathError("Недопустимый относительный путь к медиафайлу.")
        resolved = (self._media_root / relative_path).resolve()
        if not resolved.is_relative_to(self._media_root):
            raise MediaPathError("Попытка выхода за пределы директории медиахранилища.")
        return resolved

    def delete_files(self, relative_paths: Iterable[str]) -> None:
        parents_to_check: set[Path] = set()
        for rel_path in relative_paths:
            try:
                target = self.resolve_safe_path(rel_path)
            except MediaPathError:
                continue
            target.unlink(missing_ok=True)
            parents_to_check.add(target.parent)

        for parent in sorted(parents_to_check, key=lambda p: len(p.parts), reverse=True):
            current = parent
            while current != self._media_root and current.is_relative_to(self._media_root):
                try:
                    current.rmdir()
                except OSError:
                    break
                current = current.parent

    def _compute_signature(
        self,
        *,
        photo_id: uuid.UUID,
        user_id: uuid.UUID,
        variant: str,
        exp: int,
    ) -> str:
        payload = f"{photo_id}:{variant}:{user_id}:{exp}".encode("utf-8")
        return hmac.new(self._signing_secret, payload, hashlib.sha256).hexdigest()

    def sign_media_url(
        self,
        *,
        photo_id: uuid.UUID,
        user_id: uuid.UUID,
        variant: MediaVariant,
        ttl_seconds: int | None = None,
    ) -> str:
        ttl = ttl_seconds if ttl_seconds is not None else self._url_ttl_seconds
        exp = int(time.time()) + ttl
        sig = self._compute_signature(
            photo_id=photo_id,
            user_id=user_id,
            variant=variant,
            exp=exp,
        )
        return f"/api/v1/media/{photo_id}/{variant}?uid={user_id}&exp={exp}&sig={sig}"

    def verify_media_signature(
        self,
        *,
        photo_id: uuid.UUID,
        user_id: uuid.UUID,
        variant: str,
        exp: int,
        sig: str,
    ) -> bool:
        if variant not in ("full", "thumb"):
            return False
        if exp < int(time.time()):
            return False
        expected = self._compute_signature(
            photo_id=photo_id,
            user_id=user_id,
            variant=variant,
            exp=exp,
        )
        return hmac.compare_digest(expected, sig)
