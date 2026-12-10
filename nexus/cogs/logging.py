"""Server audit event listeners. Message text is included only when explicitly enabled."""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

from nexus.database.models import LogConfiguration
from nexus.services.audit import send_audit_log
from nexus.utils.embeds import make_embed

log = logging.getLogger("nexus.cogs.logging")


class LoggingCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _include_content(self, guild_id: int, event_type: str) -> bool:
        async with self.bot.db.sessions() as session:
            config = await session.get(LogConfiguration, (guild_id, event_type))
            return bool(config and config.enabled and config.include_content)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await send_audit_log(
            self.bot,
            member.guild.id,
            "member_join",
            make_embed(
                "Member joined",
                f"**Member:** {member.mention} (`{member.id}`)\n"
                f"**Account created:** {discord.utils.format_dt(member.created_at, style='R')}\n"
                f"**Member count:** {member.guild.member_count or 'unknown'}",
                colour=discord.Colour.green(),
            ),
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await send_audit_log(
            self.bot,
            member.guild.id,
            "member_leave",
            make_embed(
                "Member left",
                f"**Member:** {member} (`{member.id}`)\n**Joined:** {discord.utils.format_dt(member.joined_at, style='R') if member.joined_at else 'unknown'}",
            ),
        )

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if payload.guild_id is None:
            return
        message = payload.cached_message
        content = ""
        author = "Unknown or uncached user"
        attachment_summary = ""
        if message is not None:
            author = f"{message.author} (`{message.author.id}`)"
            if await self._include_content(payload.guild_id, "message_delete"):
                content = message.content[:900] or "[No text content]"
            if message.attachments:
                attachment_summary = "\n**Attachments:** " + ", ".join(
                    item.filename for item in message.attachments[:5]
                )
        embed = make_embed(
            "Message deleted",
            f"**Author:** {author}\n**Channel:** <#{payload.channel_id}>\n**Message ID:** `{payload.message_id}`"
            + (f"\n**Content:** {content}" if content else "\nContent omitted or message was not cached.")
            + attachment_summary,
            colour=discord.Colour.orange(),
        )
        await send_audit_log(self.bot, payload.guild_id, "message_delete", embed)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        if payload.guild_id is None:
            return
        before = payload.cached_message
        after_content = str(payload.data.get("content", ""))
        if before is not None and before.content == after_content:
            return
        old_content = before.content if before else "[Not available in cache]"
        include_content = await self._include_content(payload.guild_id, "message_edit")
        content_text = (
            f"\n**Before:** {old_content[:700] or '[No text content]'}"
            f"\n**After:** {after_content[:700] or '[No text content]'}"
            if include_content
            else "\nMessage content omitted by server privacy settings."
        )
        author = f"{before.author} (`{before.author.id}`)" if before else "Unknown or uncached user"
        await send_audit_log(
            self.bot,
            payload.guild_id,
            "message_edit",
            make_embed(
                "Message edited",
                f"**Author:** {author}\n**Channel:** <#{payload.channel_id}>\n"
                f"**Message:** https://discord.com/channels/{payload.guild_id}/{payload.channel_id}/{payload.message_id}"
                f"{content_text}",
                colour=discord.Colour.orange(),
            ),
        )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        added = [role for role in after.roles if role not in before.roles and not role.is_default()]
        removed = [role for role in before.roles if role not in after.roles and not role.is_default()]
        if added or removed:
            details = []
            if added:
                details.append("**Added:** " + ", ".join(role.mention for role in added[:15]))
            if removed:
                details.append("**Removed:** " + ", ".join(role.name for role in removed[:15]))
            await send_audit_log(
                self.bot,
                after.guild.id,
                "member_roles",
                make_embed(
                    "Member roles changed",
                    f"**Member:** {after.mention} (`{after.id}`)\n" + "\n".join(details),
                ),
            )
        if before.nick != after.nick:
            await send_audit_log(
                self.bot,
                after.guild.id,
                "member_update",
                make_embed(
                    "Member profile updated",
                    f"**Member:** {after.mention} (`{after.id}`)\n"
                    f"**Nickname:** {before.nick or before.name} → {after.nick or after.name}",
                ),
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LoggingCog(bot))
