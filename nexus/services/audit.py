"""Deliver opt-in audit embeds to the channels configured by each server."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from sqlalchemy import select

from nexus.database.models import LogConfiguration

if TYPE_CHECKING:
    from nexus.core.bot import NexusBot

log = logging.getLogger("nexus.audit")


async def send_audit_log(
    bot: NexusBot,
    guild_id: int,
    event_type: str,
    embed: discord.Embed,
) -> bool:
    async with bot.db.sessions() as session:
        config = await session.get(LogConfiguration, (guild_id, event_type))
        if config is None or not config.enabled:
            return False
        channel_id = config.channel_id

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Configured audit channel %s is unavailable for guild %s", channel_id, guild_id)
            return False
    if not isinstance(channel, discord.abc.Messageable):
        log.warning("Configured audit target %s is not messageable", channel_id)
        return False
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException):
        log.exception("Failed to send %s audit event to channel %s", event_type, channel_id)
        return False
    return True


async def count_recent_automod_events(bot: NexusBot, guild_id: int, user_id: int, since) -> int:
    from nexus.database.models import AutoModEvent

    async with bot.db.sessions() as session:
        result = await session.execute(
            select(AutoModEvent.id).where(
                AutoModEvent.guild_id == guild_id,
                AutoModEvent.user_id == user_id,
                AutoModEvent.created_at >= since,
            )
        )
        return len(result.all())
