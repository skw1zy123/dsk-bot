"""Statistics backed only by Discord objects and persisted NEXUS records."""

from __future__ import annotations

from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import func, select

from nexus.core.errors import UserFacingError
from nexus.database.models import ModerationCase, Ticket, TicketRating, Warning, utcnow
from nexus.utils.embeds import make_embed


class StatisticsCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="stats", description="Show server and NEXUS moderation/ticket totals.")
    @app_commands.guild_only()
    async def stats(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        guild_id = interaction.guild.id
        async with self.bot.db.sessions() as session:
            open_tickets = await session.scalar(
                select(func.count(Ticket.id)).where(Ticket.guild_id == guild_id, Ticket.status == "open")
            )
            closed_tickets = await session.scalar(
                select(func.count(Ticket.id)).where(Ticket.guild_id == guild_id, Ticket.status == "closed")
            )
            cases = await session.scalar(
                select(func.count(ModerationCase.id)).where(
                    ModerationCase.guild_id == guild_id,
                    ModerationCase.status.in_(("active", "expired", "reversed")),
                )
            )
            warnings = await session.scalar(
                select(func.count(Warning.id)).where(Warning.guild_id == guild_id, Warning.active.is_(True))
            )
        embed = make_embed(f"{interaction.guild.name} · NEXUS statistics")
        embed.add_field(name="Members", value=str(interaction.guild.member_count or "unknown"), inline=True)
        embed.add_field(name="Open tickets", value=str(open_tickets or 0), inline=True)
        embed.add_field(name="Closed tickets", value=str(closed_tickets or 0), inline=True)
        embed.add_field(name="Recorded cases", value=str(cases or 0), inline=True)
        embed.add_field(name="Active warnings", value=str(warnings or 0), inline=True)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="ticketstats", description="Show ticket totals and ratings for this server.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticketstats(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        guild_id = interaction.guild.id
        async with self.bot.db.sessions() as session:
            total = await session.scalar(select(func.count(Ticket.id)).where(Ticket.guild_id == guild_id))
            open_count = await session.scalar(
                select(func.count(Ticket.id)).where(Ticket.guild_id == guild_id, Ticket.status == "open")
            )
            closed_count = await session.scalar(
                select(func.count(Ticket.id)).where(Ticket.guild_id == guild_id, Ticket.status == "closed")
            )
            average = await session.scalar(
                select(func.avg(TicketRating.rating))
                .join(Ticket, Ticket.id == TicketRating.ticket_id)
                .where(Ticket.guild_id == guild_id)
            )
        rating_text = f"{average:.2f} / 5" if average is not None else "No ratings recorded"
        embed = make_embed("Ticket statistics", f"Rating average: **{rating_text}**")
        embed.add_field(name="Total", value=str(total or 0), inline=True)
        embed.add_field(name="Open", value=str(open_count or 0), inline=True)
        embed.add_field(name="Closed", value=str(closed_count or 0), inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="leaderboard", description="Rank moderators by recorded actions in a time window."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(moderate_members=True)
    async def leaderboard(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 365] = 30,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        since = utcnow() - timedelta(days=days)
        async with self.bot.db.sessions() as session:
            rows = await session.execute(
                select(ModerationCase.moderator_id, func.count(ModerationCase.id).label("total"))
                .where(
                    ModerationCase.guild_id == interaction.guild.id,
                    ModerationCase.created_at >= since,
                    ModerationCase.status.in_(("active", "expired", "reversed")),
                )
                .group_by(ModerationCase.moderator_id)
                .order_by(func.count(ModerationCase.id).desc())
                .limit(10)
            )
        results = rows.all()
        if not results:
            await interaction.response.send_message(
                "No completed moderation actions were recorded in that period.", ephemeral=True
            )
            return
        lines = [
            f"**{position}.** <@{moderator_id}> — {total} action(s)"
            for position, (moderator_id, total) in enumerate(results, 1)
        ]
        await interaction.response.send_message(
            embed=make_embed(f"Moderator activity · last {days} days", "\n".join(lines)), ephemeral=True
        )

    @app_commands.command(name="userinfo", description="Show public server/account information for a member.")
    @app_commands.guild_only()
    async def userinfo(self, interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        target = member or interaction.user
        if not isinstance(target, discord.Member):
            raise UserFacingError("Member details are not available.")
        embed = make_embed(f"User information · {target}")
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="User ID", value=str(target.id), inline=True)
        embed.add_field(
            name="Account created", value=discord.utils.format_dt(target.created_at, style="F"), inline=True
        )
        if target.joined_at:
            embed.add_field(
                name="Joined server", value=discord.utils.format_dt(target.joined_at, style="F"), inline=True
            )
        roles = [role.mention for role in reversed(target.roles) if not role.is_default()]
        embed.add_field(name="Roles", value=", ".join(roles[:20]) or "None", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(StatisticsCog(bot))
