"""Small database health probe used by the staff-only /health command."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from nexus.core.bot import NexusBot

log = logging.getLogger("nexus.health")


async def database_is_healthy(bot: NexusBot) -> bool:
    try:
        async with bot.db.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except Exception:
        log.exception("Database health check failed")
        return False
