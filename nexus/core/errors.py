"""Central application-command error handling."""

from __future__ import annotations

import logging
import secrets

import discord
from discord import app_commands

log = logging.getLogger("nexus.errors")


class UserFacingError(Exception):
    """An expected, safe-to-show command error."""


async def send_ephemeral(interaction: discord.Interaction, content: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, ephemeral=True)
        else:
            await interaction.response.send_message(content, ephemeral=True)
    except (discord.NotFound, discord.HTTPException):
        log.debug("Could not deliver an error reply; interaction has expired or channel is unavailable.")


def _safe_error_message(error: app_commands.AppCommandError) -> str | None:
    if isinstance(error, UserFacingError):
        return str(error)
    if isinstance(error, app_commands.CommandOnCooldown):
        return f"Please wait {error.retry_after:.1f} seconds before using that command again."
    if isinstance(error, app_commands.MissingPermissions):
        return "You do not have the Discord permissions required for this command."
    if isinstance(error, app_commands.BotMissingPermissions):
        missing = ", ".join(permission.replace("_", " ") for permission in error.missing_permissions)
        return f"I am missing these permissions in this server: {missing}."
    if isinstance(error, app_commands.NoPrivateMessage):
        return "This command can only be used in a server."
    if isinstance(error, app_commands.TransformerError):
        return "One of the supplied values could not be understood. Check the command options and try again."
    if isinstance(error, app_commands.CheckFailure):
        return "You are not allowed to use this command."
    return None


async def handle_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    original = error.original if isinstance(error, app_commands.CommandInvokeError) else error
    safe_message = _safe_error_message(original)
    if safe_message is not None:
        await send_ephemeral(interaction, safe_message)
        return

    error_id = secrets.token_hex(3)
    command_name = interaction.command.qualified_name if interaction.command else "unknown"
    log.error(
        "Unhandled application command error %s in /%s (user=%s guild=%s)",
        error_id,
        command_name,
        interaction.user.id,
        interaction.guild_id,
        exc_info=(type(original), original, original.__traceback__),
    )
    await send_ephemeral(interaction, f"Something went wrong. Error reference: `{error_id}`.")
