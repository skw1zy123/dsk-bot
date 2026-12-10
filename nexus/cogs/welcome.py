"""Welcome greetings, safe join roles and a conservative join-raid alert."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from datetime import UTC, timedelta

import discord
from discord import app_commands
from discord.ext import commands

from nexus.core.errors import UserFacingError
from nexus.core.permissions import ensure_assignable_role
from nexus.database.models import GuildSettings, WelcomeConfiguration, utcnow
from nexus.services.audit import send_audit_log
from nexus.utils.embeds import make_embed

log = logging.getLogger("nexus.cogs.welcome")
RAID_JOIN_THRESHOLD = 10
RAID_WINDOW_SECONDS = 30
RAID_MODE_MINUTES = 10


class WelcomeCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._join_times: dict[int, deque[float]] = defaultdict(deque)

    async def _update_raid_window(self, guild_id: int) -> bool:
        now_monotonic = time.monotonic()
        joins = self._join_times[guild_id]
        joins.append(now_monotonic)
        while joins and now_monotonic - joins[0] > RAID_WINDOW_SECONDS:
            joins.popleft()
        triggered = len(joins) >= RAID_JOIN_THRESHOLD
        active = False
        if triggered:
            async with self.bot.db.sessions() as session, session.begin():
                settings = await session.get(GuildSettings, guild_id)
                if settings is None:
                    settings = GuildSettings(guild_id=guild_id)
                    session.add(settings)
                current = settings.raid_mode_until
                if current is not None and current.tzinfo is None:
                    current = current.replace(tzinfo=UTC)
                if current is None or current <= utcnow():
                    settings.raid_mode_until = utcnow() + timedelta(minutes=RAID_MODE_MINUTES)
                    active = True
            if active:
                await send_audit_log(
                    self.bot,
                    guild_id,
                    "automod",
                    make_embed(
                        "Possible join raid detected",
                        f"{len(joins)} members joined within {RAID_WINDOW_SECONDS} seconds. "
                        f"NEXUS enabled a temporary join-role hold for {RAID_MODE_MINUTES} minutes. "
                        "Review activity and disable raid mode when safe.",
                        colour=discord.Colour.red(),
                    ),
                )
        async with self.bot.db.sessions() as session:
            settings = await session.get(GuildSettings, guild_id)
            expires_at = settings.raid_mode_until if settings else None
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            return bool(expires_at and expires_at > utcnow())

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        guild = member.guild
        raid_mode = await self._update_raid_window(guild.id)
        async with self.bot.db.sessions() as session:
            guild_settings = await session.get(GuildSettings, guild.id)
            welcome = await session.get(WelcomeConfiguration, guild.id)
        bot_member = guild.me

        if not raid_mode and guild_settings and bot_member and bot_member.guild_permissions.manage_roles:
            role_ids = list(
                dict.fromkeys(
                    [*(guild_settings.auto_role_ids or []), *((welcome.role_ids or []) if welcome else [])]
                )
            )
            roles = []
            for role_id in role_ids:
                role = guild.get_role(role_id)
                if role is None:
                    continue
                try:
                    ensure_assignable_role(guild, role)
                except UserFacingError:
                    log.warning("Skipping unsafe join role %s for guild %s", role_id, guild.id)
                    continue
                roles.append(role)
            if roles:
                try:
                    await member.add_roles(*roles, reason="NEXUS automatic join roles")
                except (discord.Forbidden, discord.HTTPException):
                    log.exception("Failed to add configured join roles for member %s", member.id)
        elif raid_mode:
            log.info("Join roles held for member %s while temporary raid mode is active", member.id)

        if not welcome or not welcome.enabled or not welcome.channel_id:
            return
        channel = self.bot.get_channel(welcome.channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(welcome.channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                log.warning("Welcome channel %s is unavailable in guild %s", welcome.channel_id, guild.id)
                return
        if not isinstance(channel, discord.abc.Messageable):
            return
        message = welcome.message
        replacements = {
            "{mention}": member.mention,
            "{user}": discord.utils.escape_markdown(member.display_name),
            "{server}": discord.utils.escape_markdown(guild.name),
            "{member_count}": str(guild.member_count or "unknown"),
        }
        for token, value in replacements.items():
            message = message.replace(token, value)
        try:
            await channel.send(
                message[:1900],
                allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False),
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not send welcome message for member %s", member.id)

    @app_commands.command(
        name="raid-mode", description="Manually enable or disable temporary join-role protection."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def raid_mode(self, interaction: discord.Interaction, enabled: bool) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with self.bot.db.sessions() as session, session.begin():
            settings = await session.get(GuildSettings, interaction.guild.id)
            if settings is None:
                settings = GuildSettings(guild_id=interaction.guild.id)
                session.add(settings)
            settings.raid_mode_until = utcnow() + timedelta(minutes=RAID_MODE_MINUTES) if enabled else None
        state = f"enabled for {RAID_MODE_MINUTES} minutes" if enabled else "disabled"
        await interaction.response.send_message(f"Temporary join-role protection is {state}.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(WelcomeCog(bot))
