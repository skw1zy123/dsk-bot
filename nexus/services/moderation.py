"""Transactional case creation around Discord moderation API calls."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import select

from nexus.database.models import ModerationCase, Warning, utcnow

if TYPE_CHECKING:
    from nexus.core.bot import NexusBot

log = logging.getLogger("nexus.moderation")


async def create_pending_case(
    bot: NexusBot,
    *,
    guild_id: int,
    target_id: int,
    moderator_id: int,
    action: str,
    reason: str,
    expires_at: datetime | None = None,
    evidence_url: str | None = None,
) -> int:
    async with bot.db.sessions() as session, session.begin():
        case = ModerationCase(
            guild_id=guild_id,
            target_id=target_id,
            moderator_id=moderator_id,
            action=action,
            reason=reason,
            status="pending",
            expires_at=expires_at,
            evidence_url=evidence_url,
        )
        session.add(case)
        await session.flush()
        return case.id


async def set_case_status(bot: NexusBot, case_id: int, status: str) -> None:
    async with bot.db.sessions() as session, session.begin():
        case = await session.get(ModerationCase, case_id)
        if case is not None:
            case.status = status


async def create_warning(
    bot: NexusBot,
    *,
    guild_id: int,
    target_id: int,
    moderator_id: int,
    reason: str,
    evidence_url: str | None = None,
) -> int:
    async with bot.db.sessions() as session, session.begin():
        case = ModerationCase(
            guild_id=guild_id,
            target_id=target_id,
            moderator_id=moderator_id,
            action="warn",
            reason=reason,
            status="active",
            evidence_url=evidence_url,
        )
        session.add(case)
        await session.flush()
        session.add(
            Warning(
                guild_id=guild_id,
                target_id=target_id,
                moderator_id=moderator_id,
                case_id=case.id,
                reason=reason,
                active=True,
            )
        )
        return case.id


async def recent_warnings(bot: NexusBot, guild_id: int, target_id: int) -> list[Warning]:
    async with bot.db.sessions() as session:
        result = await session.scalars(
            select(Warning)
            .where(Warning.guild_id == guild_id, Warning.target_id == target_id, Warning.active.is_(True))
            .order_by(Warning.created_at.desc())
            .limit(20)
        )
        return list(result.all())


async def mark_warning_removed(bot: NexusBot, guild_id: int, case_id: int, moderator_id: int) -> bool:
    async with bot.db.sessions() as session, session.begin():
        warning = await session.scalar(
            select(Warning).where(
                Warning.guild_id == guild_id,
                Warning.case_id == case_id,
                Warning.active.is_(True),
            )
        )
        if warning is None:
            return False
        warning.active = False
        case = await session.get(ModerationCase, case_id)
        if case is not None:
            case.status = "reversed"
            case.reversed_by = moderator_id
            case.reversed_at = utcnow()
        return True
