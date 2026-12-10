"""Discord-side first-run setup and server-scoped configuration commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from nexus.core.errors import UserFacingError
from nexus.core.health import database_is_healthy
from nexus.core.permissions import ensure_assignable_role
from nexus.database.models import LogConfiguration
from nexus.database.repositories import ensure_automod_config, ensure_guild_settings, ensure_welcome_config
from nexus.utils.embeds import make_embed, success_embed

log = logging.getLogger("nexus.cogs.configuration")
LOG_EVENT_CHOICES = (
    "member_join",
    "member_leave",
    "message_delete",
    "message_edit",
    "member_roles",
    "member_update",
    "moderation",
    "ticket",
    "automod",
)


class ConfigurationCog(
    commands.GroupCog, group_name="config", group_description="Configure NEXUS for this server."
):
    @app_commands.command(name="logs", description="Route one audit event type to a channel.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        event=[
            app_commands.Choice(name=value.replace("_", " ").title(), value=value)
            for value in LOG_EVENT_CHOICES
        ]
    )
    async def configure_logs(
        self,
        interaction: discord.Interaction,
        event: app_commands.Choice[str],
        channel: discord.TextChannel,
        include_message_content: bool = False,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with interaction.client.db.sessions() as session, session.begin():
            config = await session.get(LogConfiguration, (interaction.guild.id, event.value))
            if config is None:
                config = LogConfiguration(
                    guild_id=interaction.guild.id,
                    event_type=event.value,
                    channel_id=channel.id,
                )
                session.add(config)
            config.channel_id = channel.id
            config.enabled = True
            config.include_content = include_message_content
        content_setting = (
            "Message content will be included where available."
            if include_message_content
            else "Message content is omitted."
        )
        await interaction.response.send_message(
            embed=success_embed(
                "Audit destination saved",
                f"**{event.value.replace('_', ' ').title()}** → {channel.mention}\n{content_setting}",
            ),
            ephemeral=True,
        )

    @app_commands.command(name="tickets", description="Configure private ticket channels and support staff.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def configure_tickets(
        self,
        interaction: discord.Interaction,
        category: discord.CategoryChannel | None = None,
        support_role: discord.Role | None = None,
        max_open_per_user: app_commands.Range[int, 1, 10] | None = None,
        clear_category: bool = False,
        clear_support_role: bool = False,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        if support_role is not None and support_role.is_default():
            raise UserFacingError("The @everyone role cannot be used as the ticket support role.")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_guild_settings(session, interaction.guild.id)
            if clear_category:
                settings.ticket_category_id = None
            elif category is not None:
                settings.ticket_category_id = category.id
            if clear_support_role:
                settings.ticket_support_role_id = None
            elif support_role is not None:
                settings.ticket_support_role_id = support_role.id
            if max_open_per_user is not None:
                settings.max_open_tickets = max_open_per_user
            saved_category_id = settings.ticket_category_id
            saved_support_role_id = settings.ticket_support_role_id
            saved_max_open = settings.max_open_tickets
        saved_category = interaction.guild.get_channel(saved_category_id) if saved_category_id else None
        saved_support_role = (
            interaction.guild.get_role(saved_support_role_id) if saved_support_role_id else None
        )
        await interaction.response.send_message(
            embed=success_embed(
                "Ticket settings saved",
                f"Category: {saved_category.mention if saved_category else 'not set'}\n"
                f"Support role: {saved_support_role.mention if saved_support_role else 'server managers only'}\n"
                f"Open-ticket limit: {saved_max_open} per user.",
            ),
            ephemeral=True,
        )

    @app_commands.command(
        name="welcome", description="Configure welcome channel, message, default role and enabled state."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def configure_welcome(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        message: app_commands.Range[str, 1, 1000] | None = None,
        role: discord.Role | None = None,
        enabled: bool = True,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        if role is not None:
            ensure_assignable_role(interaction.guild, role)
        async with interaction.client.db.sessions() as session, session.begin():
            config = await ensure_welcome_config(session, interaction.guild.id)
            if channel is not None:
                config.channel_id = channel.id
            if message is not None:
                config.message = message
            if role is not None and role.id not in (config.role_ids or []):
                config.role_ids = [*config.role_ids, role.id]
            config.enabled = enabled
        await interaction.response.send_message(
            embed=success_embed(
                "Welcome settings saved",
                f"Enabled: **{enabled}**\nChannel: {channel.mention if channel else 'unchanged'}\n"
                "Placeholders: `{mention}`, `{user}`, `{server}`, `{member_count}`.",
            ),
            ephemeral=True,
        )

    @app_commands.command(
        name="welcome-role", description="Add or remove one role granted by the welcome/join configuration."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def configure_welcome_role(
        self, interaction: discord.Interaction, action: app_commands.Choice[str], role: discord.Role
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        ensure_assignable_role(interaction.guild, role)
        async with interaction.client.db.sessions() as session, session.begin():
            config = await ensure_welcome_config(session, interaction.guild.id)
            role_ids = list(config.role_ids or [])
            if action.value == "add" and role.id not in role_ids:
                role_ids.append(role.id)
            elif action.value == "remove":
                role_ids = [role_id for role_id in role_ids if role_id != role.id]
            config.role_ids = role_ids
        await interaction.response.send_message(
            f"Updated welcome roles ({len(role_ids)} configured).", ephemeral=True
        )

    @app_commands.command(
        name="staff", description="Add or remove a configured support/moderation staff role."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def configure_staff(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        role: discord.Role,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        if role.is_default() or role.managed:
            raise UserFacingError("Choose a normal, non-managed server role.")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_guild_settings(session, interaction.guild.id)
            roles = list(settings.staff_role_ids or [])
            if action.value == "add" and role.id not in roles:
                roles.append(role.id)
            elif action.value == "remove":
                roles = [role_id for role_id in roles if role_id != role.id]
            settings.staff_role_ids = roles
        verb = "added to" if action.value == "add" else "removed from"
        await interaction.response.send_message(
            f"{role.mention} {verb} the configured staff roles.", ephemeral=True
        )

    @app_commands.command(
        name="warning-ladder", description="Configure optional automatic timeout escalation after warnings."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def configure_warning_ladder(
        self,
        interaction: discord.Interaction,
        threshold: app_commands.Range[int, 0, 20],
        timeout_seconds: app_commands.Range[int, 30, 2_419_200] = 3600,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_guild_settings(session, interaction.guild.id)
            settings.warning_timeout_threshold = threshold
            settings.warning_timeout_seconds = timeout_seconds
        if threshold == 0:
            description = "Automatic warning escalation is disabled."
        else:
            description = (
                f"Every {threshold} active warning(s), NEXUS will attempt a "
                f"{timeout_seconds}-second timeout when Discord permissions and role hierarchy allow it."
            )
        await interaction.response.send_message(
            embed=success_embed("Warning ladder saved", description), ephemeral=True
        )

    @app_commands.command(name="automod", description="Set core custom AutoMod thresholds and enabled state.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def configure_automod(
        self,
        interaction: discord.Interaction,
        enabled: bool,
        spam_threshold: app_commands.Range[int, 3, 20] | None = None,
        spam_window_seconds: app_commands.Range[int, 3, 60] | None = None,
        max_mentions: app_commands.Range[int, 2, 20] | None = None,
        timeout_threshold: app_commands.Range[int, 0, 20] | None = None,
        timeout_seconds: app_commands.Range[int, 30, 600] | None = None,
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_automod_config(session, interaction.guild.id)
            settings.enabled = enabled
            if spam_threshold is not None:
                settings.spam_threshold = spam_threshold
            if spam_window_seconds is not None:
                settings.spam_window_seconds = spam_window_seconds
            if max_mentions is not None:
                settings.max_mentions = max_mentions
            if timeout_threshold is not None:
                settings.timeout_threshold = timeout_threshold
            if timeout_seconds is not None:
                settings.timeout_seconds = timeout_seconds
            saved_values = (
                settings.spam_threshold,
                settings.spam_window_seconds,
                settings.max_mentions,
                settings.timeout_threshold,
            )
        saved_spam, saved_window, saved_mentions, saved_timeout = saved_values
        await interaction.response.send_message(
            embed=success_embed(
                "AutoMod settings saved",
                f"Enabled: **{enabled}** · {saved_spam} messages / {saved_window}s · "
                f"mention threshold {saved_mentions} · repeat timeout threshold {saved_timeout}.",
            ),
            ephemeral=True,
        )

    async def _update_automod_exclusion(
        self, interaction: discord.Interaction, field: str, value: int, action: str
    ) -> int:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        allowed_fields = {"excluded_channel_ids", "excluded_role_ids", "excluded_user_ids"}
        if field not in allowed_fields:
            raise RuntimeError("Unsupported AutoMod exclusion field")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_automod_config(session, interaction.guild.id)
            values = list(getattr(settings, field) or [])
            if action == "add" and value not in values:
                values.append(value)
            elif action == "remove":
                values = [item for item in values if item != value]
            setattr(settings, field, values)
            return len(values)

    @app_commands.command(
        name="automod-exclude-channel", description="Add/remove a channel exempt from custom AutoMod."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def automod_exclude_channel(
        self, interaction: discord.Interaction, action: app_commands.Choice[str], channel: discord.TextChannel
    ) -> None:
        count = await self._update_automod_exclusion(
            interaction, "excluded_channel_ids", channel.id, action.value
        )
        await interaction.response.send_message(
            f"AutoMod channel exclusions updated ({count} total).", ephemeral=True
        )

    @app_commands.command(
        name="automod-exclude-role", description="Add/remove a role exempt from custom AutoMod."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def automod_exclude_role(
        self, interaction: discord.Interaction, action: app_commands.Choice[str], role: discord.Role
    ) -> None:
        count = await self._update_automod_exclusion(interaction, "excluded_role_ids", role.id, action.value)
        await interaction.response.send_message(
            f"AutoMod role exclusions updated ({count} total).", ephemeral=True
        )

    @app_commands.command(
        name="automod-exclude-user", description="Add/remove a user exempt from custom AutoMod."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def automod_exclude_user(
        self, interaction: discord.Interaction, action: app_commands.Choice[str], user: discord.User
    ) -> None:
        count = await self._update_automod_exclusion(interaction, "excluded_user_ids", user.id, action.value)
        await interaction.response.send_message(
            f"AutoMod user exclusions updated ({count} total).", ephemeral=True
        )

    @app_commands.command(
        name="automod-term", description="Add or remove a phrase blocked by custom AutoMod."
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def configure_automod_term(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        term: app_commands.Range[str, 1, 80],
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_automod_config(session, interaction.guild.id)
            terms = list(settings.blocked_terms or [])
            if action.value == "add":
                if term.casefold() not in {value.casefold() for value in terms}:
                    terms.append(term)
            else:
                terms = [value for value in terms if value.casefold() != term.casefold()]
            settings.blocked_terms = terms
        await interaction.response.send_message(
            f"Blocked-term list updated ({len(terms)} term(s)).", ephemeral=True
        )

    @app_commands.command(
        name="automod-domain",
        description="Add or remove an allowed link domain (empty list allows all domains).",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(
        action=[
            app_commands.Choice(name="add", value="add"),
            app_commands.Choice(name="remove", value="remove"),
        ]
    )
    async def configure_automod_domain(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        domain: app_commands.Range[str, 1, 100],
    ) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        clean_domain = (
            domain.casefold()
            .strip()
            .removeprefix("https://")
            .removeprefix("http://")
            .removeprefix("www.")
            .strip("/")
        )
        if not clean_domain or any(character in clean_domain for character in " /:@"):
            raise UserFacingError("Enter a domain such as `example.com`, without a path or protocol.")
        async with interaction.client.db.sessions() as session, session.begin():
            settings = await ensure_automod_config(session, interaction.guild.id)
            domains = list(settings.allowed_domains or [])
            if action.value == "add":
                if clean_domain not in domains:
                    domains.append(clean_domain)
            else:
                domains = [value for value in domains if value != clean_domain]
            settings.allowed_domains = domains
        mode = "allow-list active" if domains else "all domains allowed"
        await interaction.response.send_message(f"Domain list updated; {mode}.", ephemeral=True)


class SetupCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="setup", description="Create this server's initial NEXUS settings rows.")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setup_server(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            raise UserFacingError("This command can only be used in a server.")
        async with self.bot.db.sessions() as session, session.begin():
            await ensure_guild_settings(session, interaction.guild.id)
            await ensure_welcome_config(session, interaction.guild.id)
            await ensure_automod_config(session, interaction.guild.id)
        embed = make_embed(
            "NEXUS is ready for server configuration",
            "Initial settings have been created. Configure `/config tickets`, `/config welcome`, "
            "`/config logs`, `/config staff`, and `/config automod` before enabling optional features.\n\n"
            "Create a ticket panel with `/ticket-panel` and role panels with `/role-panel-create`.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="health", description="Check bot and database readiness (staff only).")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def health(self, interaction: discord.Interaction) -> None:
        healthy = await database_is_healthy(self.bot)
        status = "Database connection OK" if healthy else "Database connection failed; see the bot logs."
        await interaction.response.send_message(
            embed=success_embed("NEXUS health check", status)
            if healthy
            else make_embed("NEXUS health check", status, colour=discord.Colour.red()),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ConfigurationCog())
    await bot.add_cog(SetupCog(bot))
