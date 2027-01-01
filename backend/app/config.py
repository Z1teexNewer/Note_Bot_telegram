from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Корень репозитория: <repo>/backend/app/config.py -> parents[2] == <repo>
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["dev", "prod"] = "dev"

    database_url: str = Field(
        ...,
        description="PostgreSQL async SQLAlchemy URL (postgresql+asyncpg://...)",
    )
    bot_token: str = Field(..., min_length=10)
    webapp_url: str = Field(default="https://example.com")

    media_signing_secret: str = Field(..., min_length=16)
    media_root: str = Field(default="data/media")

    init_data_ttl_seconds: int = Field(default=86400, ge=60)
    media_url_ttl_seconds: int = Field(default=1200, ge=60)
    max_photo_size_mb: int = Field(default=15, ge=1, le=50)

    api_host: str = Field(default="127.0.0.1")
    api_port: int = Field(default=8000, ge=1, le=65535)
    sql_echo: bool = Field(default=False)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must start with 'postgresql+asyncpg://'"
            )
        return value

    @property
    def media_root_path(self) -> Path:
        path = Path(self.media_root)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()

    @property
    def max_photo_size_bytes(self) -> int:
        return self.max_photo_size_mb * 1024 * 1024


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
