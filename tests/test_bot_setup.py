import discord
from discord import app_commands

from nexus.cogs.tickets import TicketControlView, TicketPanelView
from nexus.config.settings import Settings
from nexus.core.bot import EXTENSIONS, NexusBot


def test_ticket_views_are_persistent_and_callbacks_are_wired():
    views = (TicketPanelView(), TicketControlView())
    assert [len(view.children) for view in views] == [6, 6]
    for view in views:
        assert view.is_persistent()
        assert all(isinstance(item, discord.ui.Button) for item in view.children)
        assert all(item.custom_id and callable(item.callback) for item in view.children)


async def test_setup_loads_all_extensions_and_registers_commands_offline(tmp_path):
    settings = Settings(
        _env_file=None,
        DISCORD_TOKEN="offline-test-token",
        DATABASE_URL=f"sqlite+aiosqlite:///{(tmp_path / 'nexus.db').as_posix()}",
        SYNC_COMMANDS_ON_START=False,
        MEMBERS_INTENT=False,
        MESSAGE_CONTENT_INTENT=False,
    )
    bot = NexusBot(settings)
    try:
        await bot.setup_hook()
        assert set(bot.extensions) == set(EXTENSIONS)
        assert len(EXTENSIONS) == 9

        command_names = {command.name for command in bot.tree.get_commands()}
        assert {"config", "ping", "about", "warn", "ticket-panel"} <= command_names

        config = bot.tree.get_command("config")
        assert isinstance(config, app_commands.Group)
        config_commands = {command.name for command in config.commands}
        assert {
            "warning-ladder",
            "automod-exclude-channel",
            "automod-exclude-role",
            "automod-exclude-user",
        } <= (config_commands)
    finally:
        await bot.close()
