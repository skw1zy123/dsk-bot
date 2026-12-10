"""Async SQLAlchemy database lifecycle and Alembic migration runner."""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from alembic import command


class Database:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._prepare_sqlite_path(database_url)
        self.engine: AsyncEngine = create_async_engine(database_url, pool_pre_ping=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self._initialized = False

    @staticmethod
    def _prepare_sqlite_path(database_url: str) -> None:
        url = make_url(database_url)
        if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
            return
        Path(url.database).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    async def initialize(self) -> None:
        if self._initialized:
            return
        await asyncio.to_thread(self._run_alembic_upgrade)
        self._initialized = True

    def _run_alembic_upgrade(self) -> None:
        project_root = Path(__file__).resolve().parents[2]
        config = Config(str(project_root / "alembic.ini"))
        # Alembic's ConfigParser treats percent signs as interpolation syntax.
        config.set_main_option("sqlalchemy.url", self.database_url.replace("%", "%%"))
        command.upgrade(config, "head")

    async def close(self) -> None:
        await self.engine.dispose()
        self._initialized = False
