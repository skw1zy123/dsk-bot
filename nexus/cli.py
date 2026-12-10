"""Command-line entry point for the NEXUS bot."""

from __future__ import annotations

import asyncio
import logging

from nexus.config.settings import get_settings
from nexus.core.bot import NexusBot
from nexus.core.logging import configure_logging


async def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_file)
    token = settings.discord_token.get_secret_value().strip()
    if not token:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and add your bot token.")

    bot = NexusBot(settings)
    try:
        await bot.start(token)
    finally:
        await bot.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logging.getLogger("nexus").info("Shutdown requested by keyboard interrupt.")
