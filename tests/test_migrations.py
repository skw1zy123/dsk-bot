import sqlite3

from sqlalchemy import inspect, text

from nexus.core.database import Database


def _database_url(path):
    return f"sqlite+aiosqlite:///{path.as_posix()}"


async def test_alembic_migrations_create_and_upgrade_schema(tmp_path):
    database = Database(_database_url(tmp_path / "nexus.db"))
    try:
        await database.initialize()
        await database.initialize()
        async with database.engine.connect() as connection:
            tables = await connection.run_sync(lambda sync: set(inspect(sync).get_table_names()))
            guild_columns = await connection.run_sync(
                lambda sync: {column["name"] for column in inspect(sync).get_columns("guild_settings")}
            )
            revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
        assert {"guild_settings", "tickets", "moderation_cases", "automod_settings"} <= tables
        assert "warning_timeout_threshold" in guild_columns
        assert "warning_timeout_seconds" in guild_columns
        assert revision == "0002_warning_ladder"
    finally:
        await database.close()


async def test_existing_0001_database_receives_warning_ladder_columns(tmp_path):
    database_path = tmp_path / "legacy-nexus.db"
    database = Database(_database_url(database_path))
    await database.initialize()
    await database.close()

    with sqlite3.connect(database_path) as connection:
        connection.execute("ALTER TABLE guild_settings DROP COLUMN warning_timeout_threshold")
        connection.execute("ALTER TABLE guild_settings DROP COLUMN warning_timeout_seconds")
        connection.execute("UPDATE alembic_version SET version_num = '0001_initial'")

    upgraded = Database(_database_url(database_path))
    try:
        await upgraded.initialize()
        async with upgraded.engine.connect() as connection:
            guild_columns = await connection.run_sync(
                lambda sync: {column["name"] for column in inspect(sync).get_columns("guild_settings")}
            )
            revision = await connection.scalar(text("SELECT version_num FROM alembic_version"))
        assert "warning_timeout_threshold" in guild_columns
        assert "warning_timeout_seconds" in guild_columns
        assert revision == "0002_warning_ladder"
    finally:
        await upgraded.close()
