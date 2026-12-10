"""Validated application settings loaded from environment variables or .env."""

from __future__ import annotations

from functools import cached_property, lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        validate_default=True,
    )

    discord_token: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices("DISCORD_TOKEN", "NEXUS_DISCORD_TOKEN"),
    )
    database_url: str = Field(
        default="sqlite+aiosqlite:///./data/nexus.db",
        validation_alias=AliasChoices("DATABASE_URL", "NEXUS_DATABASE_URL"),
    )
    test_guild_ids_raw: str = Field(
        default="",
        validation_alias=AliasChoices("TEST_GUILD_IDS", "NEXUS_TEST_GUILD_IDS"),
    )
    owner_ids_raw: str = Field(
        default="",
        validation_alias=AliasChoices("OWNER_IDS", "NEXUS_OWNER_IDS"),
    )
    sync_commands_on_start: bool = Field(
        default=True,
        validation_alias=AliasChoices("SYNC_COMMANDS_ON_START", "NEXUS_SYNC_COMMANDS_ON_START"),
    )
    members_intent: bool = Field(
        default=True,
        validation_alias=AliasChoices("MEMBERS_INTENT", "NEXUS_MEMBERS_INTENT"),
    )
    message_content_intent: bool = Field(
        default=True,
        validation_alias=AliasChoices("MESSAGE_CONTENT_INTENT", "NEXUS_MESSAGE_CONTENT_INTENT"),
    )
    log_level: str = Field(default="INFO", validation_alias=AliasChoices("LOG_LEVEL", "NEXUS_LOG_LEVEL"))
    log_file: Path = Field(
        default=Path("logs/nexus.log"),
        validation_alias=AliasChoices("LOG_FILE", "NEXUS_LOG_FILE"),
    )
    transcripts_directory: Path = Field(
        default=Path("data/transcripts"),
        validation_alias=AliasChoices("TRANSCRIPTS_DIRECTORY", "NEXUS_TRANSCRIPTS_DIRECTORY"),
    )
    transcript_retention_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        validation_alias=AliasChoices("TRANSCRIPT_RETENTION_DAYS", "NEXUS_TRANSCRIPT_RETENTION_DAYS"),
    )

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        level = value.upper().strip()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return level

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("DATABASE_URL cannot be empty")
        if value.startswith("postgres://"):
            value = value.replace("postgres://", "postgresql+asyncpg://", 1)
        elif value.startswith("postgresql://"):
            value = value.replace("postgresql://", "postgresql+asyncpg://", 1)
        elif value.startswith("sqlite://"):
            value = value.replace("sqlite://", "sqlite+aiosqlite://", 1)
        return value

    @cached_property
    def test_guild_ids(self) -> tuple[int, ...]:
        return self._parse_ids(self.test_guild_ids_raw, "TEST_GUILD_IDS")

    @cached_property
    def owner_ids(self) -> tuple[int, ...]:
        return self._parse_ids(self.owner_ids_raw, "OWNER_IDS")

    @staticmethod
    def _parse_ids(raw: str, name: str) -> tuple[int, ...]:
        values: list[int] = []
        for item in raw.split(","):
            item = item.strip()
            if not item:
                continue
            if not item.isdecimal() or int(item) <= 0:
                raise ValueError(f"{name} must be a comma-separated list of positive Discord IDs")
            values.append(int(item))
        return tuple(dict.fromkeys(values))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
