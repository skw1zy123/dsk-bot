"""Conservative, configurable message AutoMod with per-server exclusions and audit events."""

from __future__ import annotations

import logging
import time
from datetime import timedelta

import discord
from discord.ext import commands
from sqlalchemy import func, select

from nexus.database.models import AutoModEvent, AutoModSettings, GuildSettings, utcnow
from nexus.services.audit import send_audit_log
from nexus.services.automod import AutoModEngine
from nexus.utils.embeds import make_embed

log = logging.getLogger("nexus.cogs.automod")


class AutoModCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.engine = AutoModEngine()
        self._last_notice: dict[tuple[int, int], float] = {}

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        guild = message.guild
        author = message.author
        if guild is None or author.bot or not isinstance(author, discord.Member):
            return
        if not message.content and not message.mentions and not message.role_mentions:
            return

        async with self.bot.db.sessions() as session:
            settings = await session.get(AutoModSettings, guild.id)
            guild_settings = await session.get(GuildSettings, guild.id)
        if settings is None or not settings.enabled:
            return
        if message.channel.id in (settings.excluded_channel_ids or []):
            return
        if author.id in (settings.excluded_user_ids or []):
            return
        if any(role.id in (settings.excluded_role_ids or []) for role in author.roles):
            return
        staff_role_ids = list(guild_settings.staff_role_ids or []) if guild_settings else []
        if author.guild_permissions.manage_messages or author.guild_permissions.administrator:
            return
        if any(role.id in staff_role_ids for role in author.roles):
            return

        violations = self.engine.inspect(
            guild.id,
            author.id,
            message.content,
            len(message.mentions) + len(message.role_mentions),
            settings,
        )
        if not violations:
            return

        violation = violations[0]
        deleted = False
        try:
            await message.delete()
            deleted = True
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            log.exception("Could not remove AutoMod message %s in guild %s", message.id, guild.id)

        async with self.bot.db.sessions() as session, session.begin():
            event = AutoModEvent(
                guild_id=guild.id,
                user_id=author.id,
                channel_id=message.channel.id,
                rule=violation.rule,
                detail=violation.detail[:500],
                action="deleted" if deleted else "flagged",
            )
            session.add(event)
            await session.flush()
            event_id = event.id
            threshold = settings.timeout_threshold
            timeout_seconds = settings.timeout_seconds

        timeout_applied = False
        if threshold > 0 and deleted and author.id != guild.owner_id:
            async with self.bot.db.sessions() as session:
                recent_count = await session.scalar(
                    select(func.count(AutoModEvent.id)).where(
                        AutoModEvent.guild_id == guild.id,
                        AutoModEvent.user_id == author.id,
                        AutoModEvent.created_at >= utcnow() - timedelta(minutes=10),
                    )
                )
            bot_member = guild.me
            if (
                recent_count == threshold
                and bot_member is not None
                and bot_member.guild_permissions.moderate_members
                and bot_member.top_role > author.top_role
            ):
                try:
                    await author.timeout(
                        timedelta(seconds=timeout_seconds),
                        reason=f"NEXUS AutoMod repeated violations (event #{event_id})",
                    )
                    timeout_applied = True
                    async with self.bot.db.sessions() as session, session.begin():
                        saved_event = await session.get(AutoModEvent, event_id)
                        if saved_event is not None:
                            saved_event.action = f"deleted+timeout:{timeout_seconds}s"
                except (discord.Forbidden, discord.HTTPException):
                    log.exception("AutoMod could not timeout member %s in guild %s", author.id, guild.id)

        detail = f"**Member:** {author.mention} (`{author.id}`)\n**Rule:** `{violation.rule}`\n**Details:** {violation.detail[:800]}\n**Action:** {'message removed' if deleted else 'flagged; could not remove'}"
        if timeout_applied:
            detail += f" and timeout for {timeout_seconds}s"
        await send_audit_log(
            self.bot, guild.id, "automod", make_embed("AutoMod event", detail, colour=discord.Colour.orange())
        )

        key = (guild.id, author.id)
        now = time.monotonic()
        if deleted and now - self._last_notice.get(key, 0) > 60:
            self._last_notice[key] = now
            try:
                await message.channel.send(
                    f"{author.mention}, your message was removed by the server's AutoMod rules.",
                    delete_after=8,
                    allowed_mentions=discord.AllowedMentions(users=[author], everyone=False, roles=False),
                )
            except (discord.Forbidden, discord.HTTPException):
                log.debug("Could not send AutoMod notice in guild %s", guild.id)
        if len(self._last_notice) > 10_000:
            cutoff = now - 3600
            self._last_notice = {item: stamp for item, stamp in self._last_notice.items() if stamp >= cutoff}


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AutoModCog(bot))
