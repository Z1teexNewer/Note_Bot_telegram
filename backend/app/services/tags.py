import re
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Tag
from app.repositories.tags import TagRepository

# Тёплая «акварельно-бумажная» палитра цветов для тегов
PAPER_TAG_COLORS: tuple[str, ...] = (
    "#B85D3B",  # терракота
    "#5B7A68",  # шалфей
    "#C68B3C",  # охра
    "#7A5C75",  # слива
    "#4E6E81",  # серо-синий
    "#9E5A5A",  # бордо-глина
    "#7C7A46",  # олива
    "#8C6B54",  # корица
)

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_TAG_NAME_LENGTH = 64


class TagError(ValueError):
    """Base domain error for tag operations."""


class TagValidationError(TagError):
    """Raised when tag name or color is invalid."""


class TagConflictError(TagError):
    """Raised when a user already has a tag with the same name (case-insensitive)."""


class TagNotFoundError(TagError):
    """Raised when a tag does not exist for the current user."""


def normalize_tag_name(raw_name: str) -> str:
    cleaned = " ".join(raw_name.strip().split())
    if not cleaned:
        raise TagValidationError("Название тега не может быть пустым.")
    if len(cleaned) > MAX_TAG_NAME_LENGTH:
        raise TagValidationError(
            f"Название тега не может быть длиннее {MAX_TAG_NAME_LENGTH} символов."
        )
    return cleaned


def validate_hex_color(color: str) -> str:
    cleaned = color.strip()
    if not _HEX_COLOR_RE.match(cleaned):
        raise TagValidationError("Цвет тега должен быть в формате #RRGGBB.")
    return cleaned.upper()


def pick_tag_color(existing_count: int) -> str:
    return PAPER_TAG_COLORS[existing_count % len(PAPER_TAG_COLORS)]


class TagService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = TagRepository(session)

    async def list_tags(self, user_id: uuid.UUID) -> list[Tag]:
        return await self._repo.list_by_user(user_id)

    async def create_tag(
        self,
        user_id: uuid.UUID,
        name: str,
        color: str | None = None,
    ) -> Tag:
        normalized_name = normalize_tag_name(name)
        existing = await self._repo.get_by_name(user_id, normalized_name)
        if existing is not None:
            raise TagConflictError(f"Тег «{existing.name}» уже существует.")

        if color is not None:
            validated_color = validate_hex_color(color)
        else:
            count = await self._repo.count_by_user(user_id)
            validated_color = pick_tag_color(count)

        try:
            tag = await self._repo.create(
                user_id=user_id,
                name=normalized_name,
                color=validated_color,
            )
        except IntegrityError as exc:
            await self._session.rollback()
            raise TagConflictError(f"Тег «{normalized_name}» уже существует.") from exc

        return tag

    async def get_or_create_tag(
        self,
        user_id: uuid.UUID,
        name: str,
        color: str | None = None,
    ) -> tuple[Tag, bool]:
        normalized_name = normalize_tag_name(name)
        existing = await self._repo.get_by_name(user_id, normalized_name)
        if existing is not None:
            return existing, False

        tag = await self.create_tag(user_id=user_id, name=normalized_name, color=color)
        return tag, True

    async def update_tag(
        self,
        user_id: uuid.UUID,
        tag_id: uuid.UUID,
        *,
        name: str | None = None,
        color: str | None = None,
    ) -> Tag:
        tag = await self._repo.get_by_id(user_id, tag_id)
        if tag is None:
            raise TagNotFoundError("Тег не найден.")

        if name is not None:
            normalized_name = normalize_tag_name(name)
            duplicate = await self._repo.get_by_name(user_id, normalized_name)
            if duplicate is not None and duplicate.id != tag.id:
                raise TagConflictError(f"Тег «{duplicate.name}» уже существует.")
            tag.name = normalized_name

        if color is not None:
            tag.color = validate_hex_color(color)

        await self._session.flush()
        return tag

    async def delete_tag(self, user_id: uuid.UUID, tag_id: uuid.UUID) -> None:
        deleted = await self._repo.delete(user_id, tag_id)
        if not deleted:
            raise TagNotFoundError("Тег не найден.")
