"""Local diagnostics for configuration, dependencies and database migrations."""

from __future__ import annotations

import asyncio
import importlib.metadata
import sys

from nexus.config.settings import get_settings
from nexus.core.database import Database


async def run_doctor() -> int:
    settings = get_settings()
    print(f"Python: {sys.version.split()[0]} {'OK' if sys.version_info >= (3, 11) else 'TOO OLD'}")
    print(f"discord.py: {importlib.metadata.version('discord.py')}")
    print(f"SQLAlchemy: {importlib.metadata.version('SQLAlchemy')}")
    print(f"Token configured: {'yes' if settings.discord_token.get_secret_value().strip() else 'no'}")
    print(f"Database backend: {settings.database_url.split(':', 1)[0]}")

    database = Database(settings.database_url)
    try:
        await database.initialize()
        async with database.engine.connect() as connection:
            await connection.exec_driver_sql("SELECT 1")
        print("Database connection and Alembic migrations: OK")
    except Exception as exc:
        print(f"Database/migration check failed: {type(exc).__name__}: {exc}")
        return 1
    finally:
        await database.close()
    if not settings.discord_token.get_secret_value().strip():
        print("Add DISCORD_TOKEN to .env before starting the bot.")
        return 1
    print("Local checks passed. Discord API connectivity was not tested.")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(run_doctor()))


if __name__ == "__main__":
    main()
