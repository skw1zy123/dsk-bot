from types import SimpleNamespace

from sqlalchemy import select

from nexus.database.models import ModerationCase, Warning
from nexus.services.moderation import create_warning, mark_warning_removed


async def test_warning_and_case_are_transactional_and_removable(session_factory):
    bot = SimpleNamespace(db=SimpleNamespace(sessions=session_factory))
    case_id = await create_warning(
        bot,
        guild_id=100,
        target_id=200,
        moderator_id=300,
        reason="Repeated spam",
    )
    async with session_factory() as session:
        warning = await session.scalar(select(Warning).where(Warning.case_id == case_id))
        case = await session.get(ModerationCase, case_id)
    assert warning is not None and warning.active is True
    assert case is not None and case.status == "active"

    assert await mark_warning_removed(bot, guild_id=100, case_id=case_id, moderator_id=400)
    assert not await mark_warning_removed(bot, guild_id=999, case_id=case_id, moderator_id=400)
    async with session_factory() as session:
        warning = await session.scalar(select(Warning).where(Warning.case_id == case_id))
        case = await session.get(ModerationCase, case_id)
    assert warning is not None and warning.active is False
    assert case is not None and case.status == "reversed" and case.reversed_by == 400
