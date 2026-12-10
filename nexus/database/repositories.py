"""Small shared helpers for server-scoped configuration rows."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from nexus.database.models import AutoModSettings, GuildSettings, WelcomeConfiguration


async def ensure_guild_settings(session: AsyncSession, guild_id: int) -> GuildSettings:
    settings = await session.get(GuildSettings, guild_id)
    if settings is None:
        settings = GuildSettings(guild_id=guild_id)
        session.add(settings)
        await session.flush()
    return settings


async def ensure_welcome_config(session: AsyncSession, guild_id: int) -> WelcomeConfiguration:
    config = await session.get(WelcomeConfiguration, guild_id)
    if config is None:
        config = WelcomeConfiguration(guild_id=guild_id)
        session.add(config)
        await session.flush()
    return config


async def ensure_automod_config(session: AsyncSession, guild_id: int) -> AutoModSettings:
    config = await session.get(AutoModSettings, guild_id)
    if config is None:
        config = AutoModSettings(guild_id=guild_id)
        session.add(config)
        await session.flush()
    return config
