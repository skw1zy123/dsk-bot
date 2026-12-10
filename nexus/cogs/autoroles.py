"""Persistent self-service role panels and join-role management."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select

from nexus.core.errors import UserFacingError
from nexus.core.permissions import ensure_assignable_role
from nexus.database.models import RoleConfiguration, RolePanel
from nexus.database.repositories import ensure_guild_settings
from nexus.utils.embeds import make_embed, success_embed

log = logging.getLogger("nexus.cogs.autoroles")


class RolePanelSelect(discord.ui.Select):
    def __init__(self, panel_id: int, entries: list[RoleConfiguration]) -> None:
        options: list[discord.SelectOption] = []
        for entry in entries[:25]:
            emoji = None
            if entry.emoji:
                try:
                    emoji = discord.PartialEmoji.from_str(entry.emoji)
                except (TypeError, ValueError):
                    emoji = None
            options.append(
                discord.SelectOption(
                    label=entry.label[:100],
                    value=str(entry.role_id),
                    description=entry.description[:100] if entry.description else None,
                    emoji=emoji,
                )
            )
        super().__init__(
            placeholder="Choose one role to add or remove",
            min_values=1,
            max_values=1,
            options=options,
            custom_id=f"nexus:rolepanel:{panel_id}",
        )
        self.panel_id = panel_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this panel inside the server.", ephemeral=True)
            return
        try:
            role_id = int(self.values[0])
        except (IndexError, ValueError):
            await interaction.response.send_message("That role option is invalid.", ephemeral=True)
            return
        role = interaction.guild.get_role(role_id)
        if role is None:
            await interaction.response.send_message(
                "That role no longer exists. Ask a server manager to update the panel.", ephemeral=True
            )
            return
        try:
            ensure_assignable_role(interaction.guild, role)
            bot_member = interaction.guild.me
            if bot_member is None or not bot_member.guild_permissions.manage_roles:
                raise UserFacingError("I need Manage Roles to update your roles.")
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason=f"Self-service role panel {self.panel_id}")
                message = f"Removed the **{role.name}** role."
            else:
                await interaction.user.add_roles(role, reason=f"Self-service role panel {self.panel_id}")
                message = f"Added the **{role.name}** role."
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Role panel %s failed to update role %s", self.panel_id, role_id)
            await interaction.response.send_message(
                "Discord could not update that role. Check the bot's role position.", ephemeral=True
            )
            return
        await interaction.response.send_message(message, ephemeral=True)


class RolePanelView(discord.ui.View):
    def __init__(self, panel_id: int, entries: list[RoleConfiguration]) -> None:
        super().__init__(timeout=None)
        if entries:
            self.add_item(RolePanelSelect(panel_id, entries))


class AutoRolesCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _refresh_panel(self, panel: RolePanel) -> None:
        async with self.bot.db.sessions() as session:
            entries = list(
                (
                    await session.scalars(
                        select(RoleConfiguration)
                        .where(RoleConfiguration.panel_id == panel.id)
                        .order_by(RoleConfiguration.id)
                    )
                ).all()
            )
        if panel.message_id is None:
            return
        channel = self.bot.get_channel(panel.channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            message = await channel.fetch_message(panel.message_id)
            await message.edit(
                embed=make_embed(panel.title, panel.description),
                view=RolePanelView(panel.id, entries) if entries else None,
            )
            if entries:
                self.bot.add_view(RolePanelView(panel.id, entries), message_id=message.id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.exception("Could not refresh role panel %s", panel.id)

    @app_commands.command(
        name="role-panel-create", description="Create a persistent self-service role panel."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    async def create_panel(
        self,
        interaction: discord.Interaction,
        title: app_commands.Range[str, 1, 100],
        description: app_commands.Range[str, 1, 1000],
        channel: discord.TextChannel | None = None,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        target_channel = channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            raise UserFacingError("Choose a text channel for the role panel.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        panel_message = await target_channel.send(embed=make_embed(title, description))
        async with self.bot.db.sessions() as session, session.begin():
            panel = RolePanel(
                guild_id=interaction.guild.id,
                channel_id=target_channel.id,
                message_id=panel_message.id,
                title=title,
                description=description,
                enabled=True,
            )
            session.add(panel)
            await session.flush()
            panel_id = panel.id
        await interaction.followup.send(
            embed=success_embed(
                "Role panel created",
                f"Panel ID: `#{panel_id}`. Add options with `/role-panel-add` (up to 25).",
            ),
            ephemeral=True,
        )

    @app_commands.command(name="role-panel-add", description="Add one safe, self-assignable role to a panel.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    async def add_panel_role(
        self,
        interaction: discord.Interaction,
        panel_id: int,
        role: discord.Role,
        label: app_commands.Range[str, 1, 100] | None = None,
        description: app_commands.Range[str, 1, 100] | None = None,
        emoji: app_commands.Range[str, 1, 100] | None = None,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        ensure_assignable_role(interaction.guild, role)
        async with self.bot.db.sessions() as session:
            panel = await session.get(RolePanel, panel_id)
            if panel is None or panel.guild_id != interaction.guild.id or not panel.enabled:
                raise UserFacingError("That role panel was not found in this server.")
            count = len(
                (
                    await session.scalars(
                        select(RoleConfiguration.id).where(RoleConfiguration.panel_id == panel_id)
                    )
                ).all()
            )
            existing = await session.scalar(
                select(RoleConfiguration).where(
                    RoleConfiguration.panel_id == panel_id,
                    RoleConfiguration.role_id == role.id,
                )
            )
        if existing is not None:
            raise UserFacingError("That role is already on this panel.")
        if count >= 25:
            raise UserFacingError("Discord role selects support at most 25 options per panel.")
        async with self.bot.db.sessions() as session, session.begin():
            session.add(
                RoleConfiguration(
                    panel_id=panel_id,
                    role_id=role.id,
                    label=(label or role.name)[:100],
                    description=description[:100] if description else None,
                    emoji=emoji,
                )
            )
        await self._refresh_panel(panel)
        await interaction.response.send_message(
            f"Added **{role.name}** to panel `#{panel_id}`.", ephemeral=True
        )

    @app_commands.command(name="role-panel-remove", description="Remove a role option from a panel.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    async def remove_panel_role(
        self,
        interaction: discord.Interaction,
        panel_id: int,
        role: discord.Role,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with self.bot.db.sessions() as session:
            panel = await session.get(RolePanel, panel_id)
            if panel is None or panel.guild_id != interaction.guild.id:
                raise UserFacingError("That role panel was not found in this server.")
            entry = await session.scalar(
                select(RoleConfiguration).where(
                    RoleConfiguration.panel_id == panel_id,
                    RoleConfiguration.role_id == role.id,
                )
            )
            if entry is None:
                raise UserFacingError("That role is not configured on this panel.")
        async with self.bot.db.sessions() as session, session.begin():
            current = await session.get(RoleConfiguration, entry.id)
            if current is not None:
                await session.delete(current)
        await self._refresh_panel(panel)
        await interaction.response.send_message(
            f"Removed **{role.name}** from panel `#{panel_id}`.", ephemeral=True
        )

    @app_commands.command(name="autorole", description="Add or remove a role automatically granted on join.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def autorole(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        role: discord.Role,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        ensure_assignable_role(interaction.guild, role)
        bot_member = interaction.guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_roles:
            raise UserFacingError("I need Manage Roles to assign join roles.")
        async with self.bot.db.sessions() as session, session.begin():
            settings = await ensure_guild_settings(session, interaction.guild.id)
            role_ids = list(settings.auto_role_ids or [])
            if action.value == "add":
                if role.id not in role_ids:
                    role_ids.append(role.id)
            else:
                role_ids = [role_id for role_id in role_ids if role_id != role.id]
            settings.auto_role_ids = role_ids
        message = (
            f"**{role.name}** will be assigned to new members."
            if action.value == "add"
            else f"Removed **{role.name}** from join roles."
        )
        await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AutoRolesCog(bot))
