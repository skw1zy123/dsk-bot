"""Persistent ticket panels, private channels, staff controls and transcripts."""

from __future__ import annotations

import asyncio
import io
import logging
import re
from datetime import timedelta
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks
from sqlalchemy import func, select

from nexus.core.errors import UserFacingError, send_ephemeral
from nexus.core.permissions import is_staff
from nexus.database.models import (
    GuildSettings,
    Ticket,
    TicketRating,
    TicketStaffAssignment,
    utcnow,
)
from nexus.database.repositories import ensure_guild_settings
from nexus.services.audit import send_audit_log
from nexus.services.transcript import render_transcript
from nexus.utils.embeds import make_embed

log = logging.getLogger("nexus.cogs.tickets")
TICKET_CATEGORIES = {
    "support": "Support",
    "complaint": "Complaint",
    "appeal": "Appeal",
    "partnership": "Partnership",
    "question": "Question",
    "other": "Other",
}
_USER_ID_RE = re.compile(r"^(?:<@!?(\d+)>|(\d+))$")


async def _dispatch_component(interaction: discord.Interaction, method_name: str, *args) -> None:
    cog = interaction.client.get_cog("TicketsCog")
    if not isinstance(cog, TicketsCog):
        await send_ephemeral(interaction, "Ticket services are temporarily unavailable.")
        return
    try:
        await getattr(cog, method_name)(interaction, *args)
    except UserFacingError as exc:
        await send_ephemeral(interaction, str(exc))
    except Exception:
        error_id = f"ticket-{interaction.id:x}"
        log.exception("Unhandled ticket component error %s", error_id)
        await send_ephemeral(interaction, f"The ticket action failed. Reference: `{error_id}`.")


class TicketPanelView(discord.ui.View):
    """Persistent category buttons; custom IDs are stable across restarts."""

    def __init__(self) -> None:
        super().__init__(timeout=None)
        for category, label in TICKET_CATEGORIES.items():
            button = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary,
                custom_id=f"nexus:ticket:create:{category}",
            )

            async def callback(interaction: discord.Interaction, selected: str = category) -> None:
                await interaction.response.send_modal(TicketCreateModal(selected))

            button.callback = callback
            self.add_item(button)


class TicketControlView(discord.ui.View):
    """Persistent ticket-channel controls resolved against the channel's DB row."""

    def __init__(self) -> None:
        super().__init__(timeout=None)
        controls = (
            ("Claim", discord.ButtonStyle.success, "nexus:ticket:claim", self._claim),
            ("Close", discord.ButtonStyle.danger, "nexus:ticket:close", self._close),
            ("Reopen", discord.ButtonStyle.primary, "nexus:ticket:reopen", self._reopen),
            ("Add member", discord.ButtonStyle.secondary, "nexus:ticket:add_member", self._add_member),
            (
                "Remove member",
                discord.ButtonStyle.secondary,
                "nexus:ticket:remove_member",
                self._remove_member,
            ),
            ("Transcript", discord.ButtonStyle.secondary, "nexus:ticket:transcript", self._transcript),
        )
        for label, style, custom_id, callback in controls:
            button = discord.ui.Button(label=label, style=style, custom_id=custom_id)
            button.callback = callback
            self.add_item(button)

    async def _claim(self, interaction: discord.Interaction) -> None:
        await _dispatch_component(interaction, "claim_ticket")

    async def _close(self, interaction: discord.Interaction) -> None:
        ticket = await _find_ticket(interaction)
        if ticket is None:
            await send_ephemeral(interaction, "This channel is not an active NEXUS ticket.")
            return
        await interaction.response.send_modal(TicketActionModal(ticket.id, "close"))

    async def _reopen(self, interaction: discord.Interaction) -> None:
        await _dispatch_component(interaction, "reopen_ticket")

    async def _add_member(self, interaction: discord.Interaction) -> None:
        ticket = await _find_ticket(interaction)
        if ticket is None:
            await send_ephemeral(interaction, "This channel is not a NEXUS ticket.")
            return
        await interaction.response.send_modal(TicketActionModal(ticket.id, "add_member"))

    async def _remove_member(self, interaction: discord.Interaction) -> None:
        ticket = await _find_ticket(interaction)
        if ticket is None:
            await send_ephemeral(interaction, "This channel is not a NEXUS ticket.")
            return
        await interaction.response.send_modal(TicketActionModal(ticket.id, "remove_member"))

    async def _transcript(self, interaction: discord.Interaction) -> None:
        await _dispatch_component(interaction, "send_transcript")


async def _find_ticket(interaction: discord.Interaction) -> Ticket | None:
    if interaction.guild_id is None or interaction.channel_id is None:
        return None
    async with interaction.client.db.sessions() as session:
        return await session.scalar(
            select(Ticket).where(
                Ticket.guild_id == interaction.guild_id,
                Ticket.channel_id == interaction.channel_id,
            )
        )


class TicketCreateModal(discord.ui.Modal):
    def __init__(self, category: str) -> None:
        super().__init__(title=f"Open {TICKET_CATEGORIES[category]} ticket")
        self.category = category
        self.ticket_title = discord.ui.TextInput(label="Title", max_length=100, required=True)
        self.description = discord.ui.TextInput(
            label="Describe your request", style=discord.TextStyle.paragraph, max_length=1500, required=True
        )
        self.add_item(self.ticket_title)
        self.add_item(self.description)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog("TicketsCog")
        if not isinstance(cog, TicketsCog):
            await interaction.followup.send("Ticket services are temporarily unavailable.", ephemeral=True)
            return
        try:
            channel = await cog.create_ticket(
                interaction, self.category, str(self.ticket_title), str(self.description)
            )
        except UserFacingError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        await interaction.followup.send(f"Your ticket is ready: {channel.mention}", ephemeral=True)


class TicketActionModal(discord.ui.Modal):
    def __init__(self, ticket_id: int, action: str) -> None:
        titles = {
            "close": "Close ticket",
            "add_member": "Add member to ticket",
            "remove_member": "Remove member from ticket",
            "rename": "Rename ticket",
        }
        super().__init__(title=titles[action])
        self.ticket_id = ticket_id
        self.action = action
        if action == "close":
            self.value = discord.ui.TextInput(
                label="Close reason", max_length=500, required=False, default="Resolved"
            )
        elif action in {"add_member", "remove_member"}:
            self.value = discord.ui.TextInput(
                label="User ID or mention", max_length=30, required=True, placeholder="123456789012345678"
            )
        else:
            self.value = discord.ui.TextInput(label="New channel name", max_length=90, required=True)
        self.add_item(self.value)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await _dispatch_component(
            interaction, "handle_ticket_modal", self.ticket_id, self.action, str(self.value)
        )


class TicketsCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._creation_lock = asyncio.Lock()
        self.recover_creating_tickets.start()
        self.prune_transcripts.start()

    def cog_unload(self) -> None:
        self.recover_creating_tickets.cancel()
        self.prune_transcripts.cancel()

    @tasks.loop(minutes=5)
    async def recover_creating_tickets(self) -> None:
        cutoff = utcnow() - timedelta(minutes=15)
        async with self.bot.db.sessions() as session:
            stale = list(
                (
                    await session.scalars(
                        select(Ticket).where(Ticket.status == "creating", Ticket.created_at <= cutoff)
                    )
                ).all()
            )
            pending = [(ticket.id, ticket.guild_id) for ticket in stale]
        for ticket_id, guild_id in pending:
            guild = self.bot.get_guild(guild_id)
            recovered_channel = None
            if guild is not None:
                recovered_channel = next(
                    (
                        channel
                        for channel in guild.text_channels
                        if channel.topic and f"NEXUS ticket #{ticket_id} ·" in channel.topic
                    ),
                    None,
                )
            async with self.bot.db.sessions() as session, session.begin():
                ticket = await session.get(Ticket, ticket_id)
                if ticket is None or ticket.status != "creating":
                    continue
                if recovered_channel is not None:
                    ticket.channel_id = recovered_channel.id
                    ticket.status = "open"
                    ticket.updated_at = utcnow()
                    log.info("Recovered ticket #%s after interrupted startup", ticket_id)
                else:
                    ticket.status = "failed"
                    ticket.updated_at = utcnow()
                    log.warning("Marked incomplete ticket #%s as failed", ticket_id)

    @recover_creating_tickets.before_loop
    async def before_recover_creating_tickets(self) -> None:
        await self.bot.wait_until_ready()

    @tasks.loop(hours=24)
    async def prune_transcripts(self) -> None:
        cutoff = utcnow() - timedelta(days=self.bot.settings.transcript_retention_days)
        async with self.bot.db.sessions() as session:
            rows = await session.execute(
                select(Ticket.id, Ticket.transcript_path).where(
                    Ticket.transcript_path.is_not(None),
                    Ticket.closed_at.is_not(None),
                    Ticket.closed_at <= cutoff,
                )
            )
            expired = rows.all()
        base_dir = await asyncio.to_thread(Path(self.bot.settings.transcripts_directory).resolve)
        for ticket_id, stored_path in expired:
            path = await asyncio.to_thread(Path(stored_path).resolve)
            if not path.is_relative_to(base_dir):
                log.error(
                    "Refusing to delete transcript outside configured directory for ticket #%s", ticket_id
                )
                continue
            try:
                await asyncio.to_thread(path.unlink, missing_ok=True)
            except OSError:
                log.exception("Could not remove expired transcript for ticket #%s", ticket_id)
                continue
            async with self.bot.db.sessions() as session, session.begin():
                ticket = await session.get(Ticket, ticket_id)
                if ticket is not None:
                    ticket.transcript_path = None

    @prune_transcripts.before_loop
    async def before_prune_transcripts(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(
        name="ticket-panel", description="Post a persistent ticket-opening panel in this channel."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ticket_panel(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            raise UserFacingError("Run this command in a server text channel.")
        embed = make_embed(
            "Contact the team",
            "Choose a category below. A private channel will be created for your request.",
        )
        await interaction.response.send_message(embed=embed, view=TicketPanelView())
        message = await interaction.original_response()
        self.bot.add_view(TicketPanelView(), message_id=message.id)

    async def create_ticket(
        self,
        interaction: discord.Interaction,
        category: str,
        title: str,
        description: str,
    ) -> discord.TextChannel:
        guild = interaction.guild
        opener = interaction.user
        if guild is None or not isinstance(opener, discord.Member):
            raise UserFacingError("Tickets can only be opened inside a server.")
        if category not in TICKET_CATEGORIES:
            raise UserFacingError("That ticket category is not available.")

        async with self._creation_lock:
            async with self.bot.db.sessions() as session:
                async with session.begin():
                    settings = await ensure_guild_settings(session, guild.id)
                    open_count = await session.scalar(
                        select(func.count(Ticket.id)).where(
                            Ticket.guild_id == guild.id,
                            Ticket.opener_id == opener.id,
                            Ticket.status.in_(("creating", "open")),
                        )
                    )
                    if (open_count or 0) >= settings.max_open_tickets:
                        raise UserFacingError(
                            f"You already have {settings.max_open_tickets} open ticket(s). Please use an existing one first."
                        )
                    ticket = Ticket(
                        guild_id=guild.id,
                        opener_id=opener.id,
                        category=category,
                        title=title.strip()[:100],
                        description=description.strip()[:1500],
                        status="creating",
                    )
                    session.add(ticket)
                    await session.flush()
                    ticket_id = ticket.id
                    category_id = settings.ticket_category_id
                    support_role_id = settings.ticket_support_role_id

        bot_member = guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_channels:
            await self._set_ticket_status(ticket_id, "failed")
            raise UserFacingError("I need Manage Channels to create a private ticket.")

        category_channel = guild.get_channel(category_id) if category_id else None
        if category_id and category_channel is None:
            log.warning("Ticket category %s configured for guild %s was not found", category_id, guild.id)
        support_role = guild.get_role(support_role_id) if support_role_id else None
        if support_role_id and support_role is None:
            await self._set_ticket_status(ticket_id, "failed")
            raise UserFacingError(
                "The configured ticket support role no longer exists. Update `/config tickets`."
            )

        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            opener: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True,
            ),
        }
        if support_role is not None:
            overwrites[support_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True
            )

        safe_name = re.sub(r"[^a-z0-9-]+", "-", opener.display_name.casefold()).strip("-")[:24] or "member"
        channel: discord.TextChannel | None = None
        try:
            channel = await guild.create_text_channel(
                name=f"ticket-{ticket_id:04d}-{safe_name}",
                category=category_channel if isinstance(category_channel, discord.CategoryChannel) else None,
                overwrites=overwrites,
                topic=f"NEXUS ticket #{ticket_id} · opener {opener.id} · {TICKET_CATEGORIES[category]}",
                reason=f"Ticket #{ticket_id} opened by {opener} ({opener.id})",
            )
            embed = make_embed(
                f"Ticket #{ticket_id} · {TICKET_CATEGORIES[category]}",
                f"**{title.strip()[:100]}**\n\n{description.strip()[:1500]}",
            )
            embed.set_footer(text=f"Opened by {opener} · {opener.id}")
            await channel.send(
                embed=embed, view=TicketControlView(), allowed_mentions=discord.AllowedMentions.none()
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            if channel is not None:
                try:
                    await channel.delete(reason=f"Cleaning up failed ticket #{ticket_id}")
                except (discord.Forbidden, discord.HTTPException):
                    log.exception("Could not clean up failed ticket channel %s", channel.id)
            await self._set_ticket_status(ticket_id, "failed")
            log.warning("Could not create ticket channel for ticket #%s: %s", ticket_id, exc)
            raise UserFacingError(
                "Discord could not create the private ticket. Check channel permissions and try again."
            ) from exc

        async with self.bot.db.sessions() as session, session.begin():
            ticket = await session.get(Ticket, ticket_id)
            if ticket is not None:
                ticket.channel_id = channel.id
                ticket.status = "open"
                ticket.updated_at = utcnow()
        self.bot.add_view(TicketControlView(), message_id=channel.last_message_id)
        await send_audit_log(
            self.bot,
            guild.id,
            "ticket",
            make_embed(
                f"Ticket #{ticket_id} opened",
                f"**Category:** {TICKET_CATEGORIES[category]}\n**Opener:** {opener.mention}\n**Channel:** {channel.mention}",
            ),
        )
        return channel

    async def _ticket_for_interaction(self, interaction: discord.Interaction) -> Ticket:
        ticket = await _find_ticket(interaction)
        if ticket is None:
            raise UserFacingError("This channel is not a NEXUS ticket.")
        return ticket

    async def _staff_role_ids(self, guild_id: int) -> list[int]:
        async with self.bot.db.sessions() as session:
            settings = await session.get(GuildSettings, guild_id)
            if settings is None:
                return []
            roles = list(settings.staff_role_ids or [])
            if settings.ticket_support_role_id:
                roles.append(settings.ticket_support_role_id)
            return roles

    async def _require_ticket_staff(self, interaction: discord.Interaction) -> discord.Member:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise UserFacingError("This action can only be used in a server.")
        staff_roles = await self._staff_role_ids(interaction.guild.id)
        if not is_staff(interaction.user, staff_roles):
            raise UserFacingError("Only configured ticket staff or server managers can use this action.")
        return interaction.user

    async def claim_ticket(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            raise UserFacingError("This action can only be used in a server.")
        staff = await self._require_ticket_staff(interaction)
        ticket = await self._ticket_for_interaction(interaction)
        if ticket.status != "open":
            raise UserFacingError("Only open tickets can be claimed.")
        if ticket.claimed_by and ticket.claimed_by != staff.id:
            raise UserFacingError(f"This ticket is already claimed by <@{ticket.claimed_by}>.")
        async with self.bot.db.sessions() as session, session.begin():
            current = await session.get(Ticket, ticket.id)
            if current is None or current.status != "open":
                raise UserFacingError("This ticket is no longer open.")
            current.claimed_by = staff.id
            current.updated_at = utcnow()
        await interaction.response.send_message(
            f"Ticket #{ticket.id} claimed by {staff.mention}.", ephemeral=True
        )
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "ticket",
            make_embed(f"Ticket #{ticket.id} claimed", f"Responsible staff: {staff.mention}"),
        )

    async def close_ticket(self, interaction: discord.Interaction, ticket_id: int, reason: str) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise UserFacingError("This action can only be used in a server.")
        async with self.bot.db.sessions() as session:
            ticket = await session.get(Ticket, ticket_id)
            settings = await session.get(GuildSettings, interaction.guild.id)
            staff_roles = []
            if settings:
                staff_roles = list(settings.staff_role_ids or [])
                if settings.ticket_support_role_id:
                    staff_roles.append(settings.ticket_support_role_id)
        if (
            ticket is None
            or ticket.guild_id != interaction.guild.id
            or ticket.channel_id != interaction.channel_id
        ):
            raise UserFacingError("Ticket record not found for this channel.")
        staff = is_staff(interaction.user, staff_roles)
        if interaction.user.id != ticket.opener_id and not staff:
            raise UserFacingError("Only the ticket opener or configured staff can close this ticket.")
        if ticket.status != "open":
            raise UserFacingError("This ticket is already closed.")
        if not isinstance(interaction.channel, discord.TextChannel):
            raise UserFacingError("The ticket channel is unavailable.")

        opener = interaction.guild.get_member(ticket.opener_id)
        if opener is not None:
            overwrite = interaction.channel.overwrites_for(opener)
            overwrite.view_channel = False
            overwrite.send_messages = False
            await interaction.channel.set_permissions(
                opener, overwrite=overwrite, reason=f"Ticket #{ticket_id} closed"
            )
        closed_at = utcnow()
        async with self.bot.db.sessions() as session, session.begin():
            current = await session.get(Ticket, ticket_id)
            if current is None or current.status != "open":
                raise UserFacingError("This ticket was already closed by another action.")
            current.status = "closed"
            current.closed_by = interaction.user.id
            current.closed_at = closed_at
            current.close_reason = reason.strip()[:500] or "Resolved"
            current.updated_at = closed_at
        await interaction.channel.send(
            embed=make_embed(
                f"Ticket #{ticket_id} closed",
                f"**By:** {interaction.user.mention}\n**Reason:** {reason[:900]}",
            ),
            view=TicketControlView(),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "ticket",
            make_embed(
                f"Ticket #{ticket_id} closed",
                f"**Closed by:** {interaction.user.mention}\n**Reason:** {reason[:900]}",
            ),
        )
        await interaction.followup.send(f"Ticket #{ticket_id} closed.", ephemeral=True)

    async def reopen_ticket(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise UserFacingError("This action can only be used in a server.")
        staff = await self._require_ticket_staff(interaction)
        ticket = await self._ticket_for_interaction(interaction)
        if ticket.status != "closed":
            raise UserFacingError("This ticket is not closed.")
        if not isinstance(interaction.channel, discord.TextChannel):
            raise UserFacingError("The ticket channel is unavailable.")
        opener = interaction.guild.get_member(ticket.opener_id)
        if opener is not None:
            overwrite = interaction.channel.overwrites_for(opener)
            overwrite.view_channel = True
            overwrite.send_messages = True
            overwrite.read_message_history = True
            await interaction.channel.set_permissions(
                opener, overwrite=overwrite, reason=f"Ticket #{ticket.id} reopened"
            )
        async with self.bot.db.sessions() as session, session.begin():
            current = await session.get(Ticket, ticket.id)
            if current is None:
                raise UserFacingError("Ticket record not found.")
            current.status = "open"
            current.closed_at = None
            current.closed_by = None
            current.close_reason = None
            current.updated_at = utcnow()
        await interaction.channel.send(
            f"Ticket reopened by {staff.mention}.", allowed_mentions=discord.AllowedMentions.none()
        )
        await interaction.response.send_message(f"Ticket #{ticket.id} reopened.", ephemeral=True)
        await send_audit_log(
            self.bot,
            interaction.guild.id,
            "ticket",
            make_embed(f"Ticket #{ticket.id} reopened", f"**By:** {staff.mention}"),
        )

    async def handle_ticket_modal(
        self,
        interaction: discord.Interaction,
        ticket_id: int,
        action: str,
        value: str,
    ) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise UserFacingError("This action can only be used in a server.")
        ticket = await self._ticket_for_interaction(interaction)
        if ticket.id != ticket_id:
            raise UserFacingError("Ticket context changed. Please use the controls in this channel.")
        await self._require_ticket_staff(interaction)
        if not isinstance(interaction.channel, discord.TextChannel):
            raise UserFacingError("The ticket channel is unavailable.")

        if action == "close":
            await self.close_ticket(interaction, ticket_id, value)
            return
        if action == "rename":
            name = re.sub(r"[^a-zA-Z0-9-]+", "-", value).strip("-").lower()[:90]
            if not name:
                raise UserFacingError("Choose a channel name containing letters or numbers.")
            await interaction.channel.edit(
                name=name, reason=f"Renamed ticket #{ticket_id} by {interaction.user}"
            )
            await interaction.followup.send("Ticket channel renamed.", ephemeral=True)
            return

        match = _USER_ID_RE.fullmatch(value.strip())
        if match is None:
            raise UserFacingError("Enter a valid user ID or mention.")
        user_id = int(match.group(1) or match.group(2))
        member = interaction.guild.get_member(user_id)
        if member is None:
            raise UserFacingError("That user is not currently in this server.")
        if member.id == ticket.opener_id:
            raise UserFacingError("The ticket opener's access is managed by the ticket state.")

        if action == "add_member":
            await interaction.channel.set_permissions(
                member,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                reason=f"Added to ticket #{ticket_id} by {interaction.user}",
            )
            async with self.bot.db.sessions() as session, session.begin():
                assignment = await session.scalar(
                    select(TicketStaffAssignment).where(
                        TicketStaffAssignment.ticket_id == ticket_id,
                        TicketStaffAssignment.user_id == member.id,
                    )
                )
                if assignment is None:
                    session.add(
                        TicketStaffAssignment(
                            ticket_id=ticket_id,
                            user_id=member.id,
                            added_by=interaction.user.id,
                            active=True,
                        )
                    )
                else:
                    assignment.active = True
                    assignment.added_by = interaction.user.id
            await interaction.channel.send(
                f"{member.mention} was added to this ticket.", allowed_mentions=discord.AllowedMentions.none()
            )
            await interaction.followup.send(f"Added {member} to the ticket.", ephemeral=True)
            return

        if action == "remove_member":
            async with self.bot.db.sessions() as session, session.begin():
                assignment = await session.scalar(
                    select(TicketStaffAssignment).where(
                        TicketStaffAssignment.ticket_id == ticket_id,
                        TicketStaffAssignment.user_id == member.id,
                        TicketStaffAssignment.active.is_(True),
                    )
                )
                if assignment is None:
                    raise UserFacingError("That user is not an added participant on this ticket.")
                assignment.active = False
            await interaction.channel.set_permissions(
                member, overwrite=None, reason=f"Removed from ticket #{ticket_id} by {interaction.user}"
            )
            await interaction.channel.send(
                f"{member.mention} was removed from this ticket.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await interaction.followup.send(f"Removed {member} from the ticket.", ephemeral=True)
            return
        raise UserFacingError("Unsupported ticket action.")

    async def send_transcript(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            raise UserFacingError("This action can only be used in a server.")
        await self._require_ticket_staff(interaction)
        ticket = await self._ticket_for_interaction(interaction)
        if not isinstance(interaction.channel, discord.TextChannel):
            raise UserFacingError("The ticket channel is unavailable.")
        messages = [message async for message in interaction.channel.history(limit=1000, oldest_first=True)]
        transcript = render_transcript(messages, title=f"NEXUS Ticket #{ticket.id}")
        base_dir = Path(self.bot.settings.transcripts_directory)
        target_dir = base_dir / str(interaction.guild.id)
        await asyncio.to_thread(target_dir.mkdir, parents=True, exist_ok=True, mode=0o700)
        path = target_dir / f"ticket-{ticket.id}.html"
        await asyncio.to_thread(path.write_text, transcript, encoding="utf-8")
        await asyncio.to_thread(path.chmod, 0o600)
        async with self.bot.db.sessions() as session, session.begin():
            current = await session.get(Ticket, ticket.id)
            if current is not None:
                current.transcript_path = str(path)
        file = discord.File(
            io.BytesIO(transcript.encode("utf-8")), filename=f"ticket-{ticket.id}-transcript.html"
        )
        await interaction.followup.send(
            content=f"Transcript for ticket #{ticket.id} (up to the most recent 1,000 messages).",
            file=file,
            ephemeral=True,
        )

    async def rate_ticket(
        self,
        interaction: discord.Interaction,
        ticket_id: int,
        rating: int,
        comment: str | None,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with self.bot.db.sessions() as session:
            ticket = await session.get(Ticket, ticket_id)
            existing = await session.scalar(
                select(TicketRating).where(
                    TicketRating.ticket_id == ticket_id,
                    TicketRating.user_id == interaction.user.id,
                )
            )
        if (
            ticket is None
            or ticket.guild_id != interaction.guild.id
            or ticket.opener_id != interaction.user.id
        ):
            raise UserFacingError("That ticket does not belong to you in this server.")
        if ticket.status != "closed":
            raise UserFacingError("You can rate a ticket after it has been closed.")
        if existing is not None:
            raise UserFacingError("You have already rated this ticket.")
        async with self.bot.db.sessions() as session, session.begin():
            session.add(
                TicketRating(ticket_id=ticket_id, user_id=interaction.user.id, rating=rating, comment=comment)
            )
        await interaction.response.send_message("Thank you for your feedback.", ephemeral=True)

    async def _set_ticket_status(self, ticket_id: int, status: str) -> None:
        async with self.bot.db.sessions() as session, session.begin():
            ticket = await session.get(Ticket, ticket_id)
            if ticket is not None:
                ticket.status = status
                ticket.updated_at = utcnow()

    @app_commands.command(name="ticket-rate", description="Rate one of your closed tickets (1–5).")
    @app_commands.guild_only()
    async def ticket_rate(
        self,
        interaction: discord.Interaction,
        ticket_id: int,
        rating: app_commands.Range[int, 1, 5],
        comment: app_commands.Range[str, 1, 500] | None = None,
    ) -> None:
        await self.rate_ticket(interaction, ticket_id, rating, comment)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TicketsCog(bot))
