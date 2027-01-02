from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.models import User
from app.repositories.users import UserRepository
from app.storage.media_storage import MediaStorage


def make_test_image_bytes(
    width: int = 800,
    height: int = 600,
    color: tuple[int, int, int] = (184, 93, 59),
) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Isolated PostgreSQL session per test via outer transaction + SAVEPOINT rollback."""
    settings = get_settings()
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    async with engine.connect() as conn:
        outer_tx = await conn.begin()
        session = AsyncSession(
            bind=conn,
            expire_on_commit=False,
            autoflush=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield session
        finally:
            await session.close()
            await outer_tx.rollback()
    await engine.dispose()


@pytest.fixture
def media_storage(tmp_path: Path) -> MediaStorage:
    return MediaStorage(
        media_root=tmp_path / "media",
        signing_secret="test-media-signing-secret-32-chars",
        max_size_bytes=15 * 1024 * 1024,
        url_ttl_seconds=1200,
    )


@pytest.fixture
async def user_a(db_session: AsyncSession) -> User:
    repo = UserRepository(db_session)
    user = await repo.upsert_telegram_user(
        telegram_id=100_000_001,
        username="alice_test",
        first_name="Alice",
    )
    await db_session.commit()
    return user


@pytest.fixture
async def user_b(db_session: AsyncSession) -> User:
    repo = UserRepository(db_session)
    user = await repo.upsert_telegram_user(
        telegram_id=100_000_002,
        username="bob_test",
        first_name="Bob",
    )
    await db_session.commit()
    return user
