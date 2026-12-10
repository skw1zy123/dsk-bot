"""Audited moderation commands with role hierarchy and bot-permission checks."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import func, select

from nexus.core.errors import UserFacingError
from nexus.core.permissions import ensure_actor_can_target, ensure_member_action
from nexus.database.models import GuildSettings, ModerationCase, Warning, utcnow
from nexus.services.audit import send_audit_log
from nexus.services.moderation import (
    create_pending_case,
    create_warning,
    mark_warning_removed,
    set_case_status,
)
from nexus.utils.duration import humanize_duration, parse_duration
from nexus.utils.embeds import make_embed, success_embed

log = logging.getLogger("nexus.cogs.moderation")
MAX_TIMEOUT = timedelta(days=28)


class ModerationCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.expire_cases.start()

    def cog_unload(self) -> None:
        self.expire_cases.cancel()

    @tasks.loop(minutes=5)
    async def expire_cases(self) -> None:
        now = utcnow()
        async with self.bot.db.sessions() as session, session.begin():
            cases = await session.scalars(
                select(ModerationCase).where(
                    ModerationCase.action == "timeout",
                    ModerationCase.status == "active",
                    ModerationCase.expires_at.is_not(None),
                    ModerationCase.expires_at <= now,
                )
            )
            for case in cases:
                case.status = "expired"

    @expire_cases.before_loop
    async def before_expire_cases(self) -> None:
        await self.bot.wait_until_ready()

    @staticmethod
    def _guild_member(interaction: discord.Interaction) -> tuple[discord.Guild, discord.Member]:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise UserFacingError("This command can only be used in a server.")
        return interaction.guild, interaction.user

    async def _record_action(
        self,
        interaction: discord.Interaction,
        target_id: int,
        action: str,
        reason: str,
        operation: Callable[[], Awaitable[None]],
        *,
        expires_at=None,
    ) -> int:
        guild, moderator = self._guild_member(interaction)
        case_id = await create_pending_case(
            self.bot,
            guild_id=guild.id,
            target_id=target_id,
            moderator_id=moderator.id,
            action=action,
            reason=reason,
            expires_at=expires_at,
        )
        try:
            await operation()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
            await set_case_status(self.bot, case_id, "failed")
            log.warning("Discord rejected moderation action %s for case %s: %s", action, case_id, exc)
            raise UserFacingError(
                f"Discord could not complete that {action} action. Check bot permissions and try again."
            ) from exc
        except Exception:
            await set_case_status(self.bot, case_id, "failed")
            log.exception("Unexpected failure in moderation action %s for case %s", action, case_id)
            raise

        await set_case_status(self.bot, case_id, "active")
        embed = make_embed(
            f"Moderation · {action.title()}",
            f"**Target:** <@{target_id}> (`{target_id}`)\n"
            f"**Moderator:** {moderator.mention} (`{moderator.id}`)\n"
            f"**Case:** `#{case_id}`\n**Reason:** {reason[:900]}",
            colour=discord.Colour.orange(),
        )
        await send_audit_log(self.bot, guild.id, "moderation", embed)
        return case_id

    @app_commands.command(name="ban", description="Ban a member and save an auditable case.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(ban_members=True)
    @app_commands.describe(member="Member to ban", reason="Why this member is being banned")
    async def ban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 500] = "No reason provided",
    ) -> None:
        guild, actor = self._guild_member(interaction)
        ensure_member_action(guild, actor, guild.me, member, "ban_members")
        await interaction.response.defer(ephemeral=True, thinking=True)
        case_id = await self._record_action(
            interaction,
            member.id,
            "ban",
            reason,
            lambda: member.ban(reason=reason, delete_message_seconds=0),
        )
        await interaction.followup.send(
            embed=success_embed("Member banned", f"Case `#{case_id}` recorded."), ephemeral=True
        )

    @app_commands.command(name="unban", description="Unban a user by Discord ID.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(ban_members=True)
    async def unban(
        self,
        interaction: discord.Interaction,
        user_id: app_commands.Range[int, 1, 9_223_372_036_854_775_807],
        reason: app_commands.Range[str, 1, 500] = "No reason provided",
    ) -> None:
        guild, actor = self._guild_member(interaction)
        if guild.me is None or not guild.me.guild_permissions.ban_members:
            raise UserFacingError("I need the Ban Members permission.")
        if user_id == guild.owner_id:
            raise UserFacingError("The server owner cannot be unbanned by this command.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        case_id = await self._record_action(
            interaction,
            user_id,
            "unban",
            reason,
            lambda: guild.unban(discord.Object(id=user_id), reason=reason),
        )
        await interaction.followup.send(
            embed=success_embed("User unbanned", f"Case `#{case_id}` recorded."), ephemeral=True
        )

    @app_commands.command(name="kick", description="Kick a member and record the action.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(kick_members=True)
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 500] = "No reason provided",
    ) -> None:
        guild, actor = self._guild_member(interaction)
        ensure_member_action(guild, actor, guild.me, member, "kick_members")
        await interaction.response.defer(ephemeral=True, thinking=True)
        case_id = await self._record_action(
            interaction, member.id, "kick", reason, lambda: member.kick(reason=reason)
        )
        await interaction.followup.send(
            embed=success_embed("Member kicked", f"Case `#{case_id}` recorded."), ephemeral=True
        )

    @app_commands.command(name="timeout", description="Temporarily timeout a member (up to 28 days).")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: app_commands.Range[str, 1, 40],
        reason: app_commands.Range[str, 1, 500] = "No reason provided",
    ) -> None:
        guild, actor = self._guild_member(interaction)
        ensure_member_action(guild, actor, guild.me, member, "moderate_members")
        try:
            delta = parse_duration(duration)
        except ValueError as exc:
            raise UserFacingError(str(exc)) from exc
        if delta > MAX_TIMEOUT:
            raise UserFacingError("Discord timeouts cannot exceed 28 days.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        expires_at = utcnow() + delta
        case_id = await self._record_action(
            interaction,
            member.id,
            "timeout",
            reason,
            lambda: member.timeout(delta, reason=reason),
            expires_at=expires_at,
        )
        await interaction.followup.send(
            embed=success_embed(
                "Member timed out", f"Duration: {humanize_duration(delta)} · Case `#{case_id}`."
            ),
            ephemeral=True,
        )

    @app_commands.command(name="untimeout", description="Remove a member's Discord timeout.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def untimeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 500] = "No reason provided",
    ) -> None:
        guild, actor = self._guild_member(interaction)
        ensure_member_action(guild, actor, guild.me, member, "moderate_members")
        await interaction.response.defer(ephemeral=True, thinking=True)
        case_id = await self._record_action(
            interaction, member.id, "untimeout", reason, lambda: member.timeout(None, reason=reason)
        )
        await interaction.followup.send(
            embed=success_embed("Timeout removed", f"Case `#{case_id}` recorded."), ephemeral=True
        )

    @app_commands.command(name="warn", description="Issue a persistent warning to a member.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warn(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 500],
        evidence_url: app_commands.Range[str, 1, 500] | None = None,
    ) -> None:
        guild, actor = self._guild_member(interaction)
        ensure_actor_can_target(guild, actor, member, "moderate_members")
        if evidence_url is not None:
            parsed = urlparse(evidence_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise UserFacingError("Evidence must be an `http://` or `https://` URL.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        case_id = await create_warning(
            self.bot,
            guild_id=guild.id,
            target_id=member.id,
            moderator_id=actor.id,
            reason=reason,
            evidence_url=evidence_url,
        )
        timeout_case_id: int | None = None
        timeout_applied = False
        async with self.bot.db.sessions() as session:
            active_warning_count = await session.scalar(
                select(func.count(Warning.id)).where(
                    Warning.guild_id == guild.id,
                    Warning.target_id == member.id,
                    Warning.active.is_(True),
                )
            )
            guild_settings = await session.get(GuildSettings, guild.id)
        threshold = guild_settings.warning_timeout_threshold if guild_settings else 0
        timeout_seconds = guild_settings.warning_timeout_seconds if guild_settings else 3600
        bot_member = guild.me
        if (
            threshold > 0
            and active_warning_count
            and active_warning_count % threshold == 0
            and bot_member is not None
            and bot_member.guild_permissions.moderate_members
            and bot_member.top_role > member.top_role
        ):
            expires_at = utcnow() + timedelta(seconds=timeout_seconds)
            timeout_case_id = await create_pending_case(
                self.bot,
                guild_id=guild.id,
                target_id=member.id,
                moderator_id=actor.id,
                action="timeout",
                reason=f"Warning ladder: {active_warning_count} active warnings. {reason}",
                expires_at=expires_at,
            )
            try:
                await member.timeout(
                    timedelta(seconds=timeout_seconds),
                    reason=f"NEXUS warning ladder · case #{timeout_case_id}",
                )
                await set_case_status(self.bot, timeout_case_id, "active")
                timeout_applied = True
            except (discord.Forbidden, discord.HTTPException):
                await set_case_status(self.bot, timeout_case_id, "failed")
                log.exception("Warning ladder timeout failed for member %s", member.id)
        ladder_result = (
            f"\n**Automatic timeout:** applied as case `#{timeout_case_id}`."
            if timeout_applied
            else f"\n**Automatic timeout:** failed (case `#{timeout_case_id}`)."
            if timeout_case_id is not None
            else ""
        )
        await send_audit_log(
            self.bot,
            guild.id,
            "moderation",
            make_embed(
                "Moderation · Warning",
                f"**Target:** {member.mention} (`{member.id}`)\n**Moderator:** {actor.mention}\n"
                f"**Case:** `#{case_id}`\n**Reason:** {reason[:850]}{ladder_result}",
                colour=discord.Colour.orange(),
            ),
        )
        try:
            await member.send(f"You were warned in **{guild.name}**. Reason: {reason}")
        except (discord.Forbidden, discord.HTTPException):
            log.info("Could not DM warning case %s to user %s", case_id, member.id)
        await interaction.followup.send(
            embed=success_embed(
                "Warning issued", f"Case `#{case_id}` recorded.{ladder_result.replace(chr(10), ' ')}"
            ),
            ephemeral=True,
        )

    @app_commands.command(name="warnings", description="Show active warnings for a user ID.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def warnings(self, interaction: discord.Interaction, user_id: int) -> None:
        guild, _ = self._guild_member(interaction)
        async with self.bot.db.sessions() as session:
            rows = await session.scalars(
                select(Warning)
                .where(Warning.guild_id == guild.id, Warning.target_id == user_id, Warning.active.is_(True))
                .order_by(Warning.created_at.desc())
                .limit(15)
            )
            warnings = list(rows.all())
        if not warnings:
            await interaction.response.send_message(
                f"User `{user_id}` has no active warnings.", ephemeral=True
            )
            return
        lines = [f"`#{row.case_id}` · {row.reason[:120]} · <@{row.moderator_id}>" for row in warnings]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="unwarn", description="Remove an active warning using its case ID.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def unwarn(self, interaction: discord.Interaction, case_id: int) -> None:
        guild, actor = self._guild_member(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        removed = await mark_warning_removed(self.bot, guild.id, case_id, actor.id)
        if not removed:
            raise UserFacingError("No active warning with that case ID was found in this server.")
        await send_audit_log(
            self.bot,
            guild.id,
            "moderation",
            make_embed(
                "Moderation · Warning removed", f"**Case:** `#{case_id}`\n**Moderator:** {actor.mention}"
            ),
        )
        await interaction.followup.send(
            embed=success_embed("Warning removed", f"Case `#{case_id}` was marked reversed."), ephemeral=True
        )

    @app_commands.command(name="clear", description="Bulk-delete recent messages in this channel (1–100).")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_messages=True)
    async def clear(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 100],
        reason: app_commands.Range[str, 1, 300] = "Moderator cleanup",
    ) -> None:
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            raise UserFacingError("This command only works in a text channel or thread.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        deleted = await interaction.channel.purge(limit=amount, reason=reason)
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "moderation",
            make_embed(
                "Moderation · Messages cleared",
                f"**Moderator:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}\n"
                f"**Deleted:** {len(deleted)} message(s)\n**Reason:** {reason[:500]}",
                colour=discord.Colour.orange(),
            ),
        )
        await interaction.followup.send(f"Deleted {len(deleted)} message(s).", ephemeral=True)

    @app_commands.command(name="slowmode", description="Set this channel's slowmode delay (0 disables it).")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_channels=True)
    async def slowmode(
        self,
        interaction: discord.Interaction,
        seconds: app_commands.Range[int, 0, 21600],
    ) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            raise UserFacingError("This command only works in a standard text channel.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.channel.edit(slowmode_delay=seconds, reason=f"Changed by {interaction.user}")
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "moderation",
            make_embed(
                "Moderation · Slowmode changed",
                f"**Moderator:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}\n"
                f"**Delay:** {seconds} second(s)",
            ),
        )
        await interaction.followup.send(f"Slowmode set to {seconds} second(s).", ephemeral=True)

    @app_commands.command(name="lock", description="Prevent the @everyone role from sending messages here.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_channels=True)
    async def lock(
        self, interaction: discord.Interaction, reason: app_commands.Range[str, 1, 300] = "Moderator lock"
    ) -> None:
        if not isinstance(interaction.channel, discord.TextChannel) or interaction.guild is None:
            raise UserFacingError("This command only works in a server text channel.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        overwrite = interaction.channel.overwrites_for(interaction.guild.default_role)
        overwrite.send_messages = False
        await interaction.channel.set_permissions(
            interaction.guild.default_role, overwrite=overwrite, reason=reason
        )
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "moderation",
            make_embed(
                "Moderation · Channel locked",
                f"**Moderator:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}\n**Reason:** {reason[:500]}",
                colour=discord.Colour.orange(),
            ),
        )
        await interaction.followup.send("Channel locked for @everyone.", ephemeral=True)

    @app_commands.command(name="unlock", description="Remove this channel's @everyone send-message lock.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_channels=True)
    async def unlock(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel) or interaction.guild is None:
            raise UserFacingError("This command only works in a server text channel.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        overwrite = interaction.channel.overwrites_for(interaction.guild.default_role)
        overwrite.send_messages = None
        await interaction.channel.set_permissions(
            interaction.guild.default_role,
            overwrite=overwrite,
            reason=f"Unlocked by {interaction.user}",
        )
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "moderation",
            make_embed(
                "Moderation · Channel unlocked",
                f"**Moderator:** {interaction.user.mention}\n**Channel:** {interaction.channel.mention}",
            ),
        )
        await interaction.followup.send("Channel unlocked; inherited permissions now apply.", ephemeral=True)

    @app_commands.command(name="history", description="Show recent moderation cases for a user ID.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def history(self, interaction: discord.Interaction, user_id: int) -> None:
        guild, _ = self._guild_member(interaction)
        async with self.bot.db.sessions() as session:
            rows = await session.scalars(
                select(ModerationCase)
                .where(ModerationCase.guild_id == guild.id, ModerationCase.target_id == user_id)
                .order_by(ModerationCase.created_at.desc())
                .limit(15)
            )
            cases = list(rows.all())
        if not cases:
            await interaction.response.send_message(f"No moderation history for `{user_id}`.", ephemeral=True)
            return
        lines = [
            f"`#{case.id}` **{case.action}** · {case.status} · {case.reason[:100]} · <@{case.moderator_id}>"
            for case in cases
        ]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="case", description="View one moderation case from this server.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def case(self, interaction: discord.Interaction, case_id: int) -> None:
        guild, _ = self._guild_member(interaction)
        async with self.bot.db.sessions() as session:
            case = await session.scalar(
                select(ModerationCase).where(
                    ModerationCase.id == case_id,
                    ModerationCase.guild_id == guild.id,
                )
            )
        if case is None:
            raise UserFacingError("That case was not found in this server.")
        embed = make_embed(f"Moderation case #{case.id}", colour=discord.Colour.orange())
        embed.add_field(name="Action", value=case.action, inline=True)
        embed.add_field(name="Status", value=case.status, inline=True)
        embed.add_field(name="Target", value=f"<@{case.target_id}> (`{case.target_id}`)", inline=True)
        embed.add_field(name="Moderator", value=f"<@{case.moderator_id}>", inline=True)
        embed.add_field(name="Reason", value=case.reason[:1024], inline=False)
        embed.add_field(
            name="Created", value=discord.utils.format_dt(case.created_at, style="F"), inline=False
        )
        if case.expires_at:
            embed.add_field(
                name="Expires", value=discord.utils.format_dt(case.expires_at, style="R"), inline=True
            )
        if case.evidence_url:
            embed.add_field(name="Evidence", value=case.evidence_url[:1024], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="modstats", description="Show recorded moderator actions in this server.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def modstats(
        self, interaction: discord.Interaction, moderator: discord.Member | None = None
    ) -> None:
        guild, actor = self._guild_member(interaction)
        moderator_id = moderator.id if moderator else actor.id
        async with self.bot.db.sessions() as session:
            total = await session.scalar(
                select(func.count(ModerationCase.id)).where(
                    ModerationCase.guild_id == guild.id,
                    ModerationCase.moderator_id == moderator_id,
                    ModerationCase.status.in_(("active", "expired", "reversed")),
                )
            )
            by_action = await session.execute(
                select(ModerationCase.action, func.count(ModerationCase.id))
                .where(
                    ModerationCase.guild_id == guild.id,
                    ModerationCase.moderator_id == moderator_id,
                    ModerationCase.status.in_(("active", "expired", "reversed")),
                )
                .group_by(ModerationCase.action)
            )
        lines = [f"**{action.title()}:** {count}" for action, count in by_action.all()]
        description = f"Recorded actions: **{total or 0}**\n" + (
            "\n".join(lines) or "No actions recorded yet."
        )
        await interaction.response.send_message(
            embed=make_embed(f"Moderator statistics · {moderator or actor}", description), ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ModerationCog(bot))
