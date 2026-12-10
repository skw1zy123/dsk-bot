"""Bot class, extension loading and persistent UI registration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from nexus.core.database import Database
from nexus.core.errors import handle_app_command_error

if TYPE_CHECKING:
    from nexus.config.settings import Settings

log = logging.getLogger("nexus.bot")
EXTENSIONS = (
    "nexus.cogs.configuration",
    "nexus.cogs.general",
    "nexus.cogs.moderation",
    "nexus.cogs.tickets",
    "nexus.cogs.automod",
    "nexus.cogs.autoroles",
    "nexus.cogs.logging",
    "nexus.cogs.welcome",
    "nexus.cogs.statistics",
)


class NexusBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.members = settings.members_intent
        intents.message_content = settings.message_content_intent
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            owner_ids=set(settings.owner_ids) or None,
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.db = Database(settings.database_url)
        self.tree.on_error = handle_app_command_error
        self._database_closed = False

    async def setup_hook(self) -> None:
        log.info("Initializing database and loading %d extensions", len(EXTENSIONS))
        await self.db.initialize()
        for extension in EXTENSIONS:
            try:
                await self.load_extension(extension)
            except Exception:
                log.exception("Could not load extension %s; aborting startup", extension)
                raise

        await self._register_persistent_views()
        if self.settings.sync_commands_on_start:
            await self._sync_application_commands()

    async def _register_persistent_views(self) -> None:
        from sqlalchemy import select

        from nexus.cogs.autoroles import RolePanelView
        from nexus.cogs.tickets import TicketControlView, TicketPanelView
        from nexus.database.models import RoleConfiguration, RolePanel

        self.add_view(TicketPanelView())
        self.add_view(TicketControlView())

        async with self.db.sessions() as session:
            panels = (await session.scalars(select(RolePanel).where(RolePanel.enabled.is_(True)))).all()
            for panel in panels:
                if panel.message_id is None:
                    continue
                entries = (
                    await session.scalars(
                        select(RoleConfiguration)
                        .where(RoleConfiguration.panel_id == panel.id)
                        .order_by(RoleConfiguration.id)
                    )
                ).all()
                if entries:
                    self.add_view(RolePanelView(panel.id, entries), message_id=panel.message_id)
        log.info("Registered persistent ticket and role-panel views")

    async def _sync_application_commands(self) -> None:
        if self.settings.test_guild_ids:
            for guild_id in self.settings.test_guild_ids:
                guild = discord.Object(id=guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %d commands to development guild %s", len(synced), guild_id)
            return
        synced = await self.tree.sync()
        log.info("Synced %d global application commands", len(synced))

    async def on_ready(self) -> None:
        if self.user is not None:
            log.info("Ready as %s (%s) in %d guilds", self.user, self.user.id, len(self.guilds))

    async def on_error(self, event_method: str, *args, **kwargs) -> None:
        log.exception("Unhandled exception in Discord event %s", event_method)

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            if not self._database_closed:
                await self.db.close()
                self._database_closed = True
            log.info("NEXUS shutdown complete")
