from sqlalchemy import select

from nexus.database.models import GuildSettings, ModerationCase, Ticket
from nexus.database.repositories import ensure_guild_settings


async def test_server_settings_and_cases_are_isolated(session_factory):
    async with session_factory() as session, session.begin():
        await ensure_guild_settings(session, 1001)
        await ensure_guild_settings(session, 1002)
        session.add_all(
            [
                ModerationCase(
                    guild_id=1001,
                    target_id=22,
                    moderator_id=33,
                    action="warn",
                    reason="test",
                    status="active",
                ),
                ModerationCase(
                    guild_id=1002,
                    target_id=22,
                    moderator_id=33,
                    action="warn",
                    reason="other",
                    status="active",
                ),
            ]
        )
    async with session_factory() as session:
        settings = await session.get(GuildSettings, 1001)
        cases = list(
            (await session.scalars(select(ModerationCase).where(ModerationCase.guild_id == 1001))).all()
        )
    assert settings is not None and settings.max_open_tickets == 3
    assert len(cases) == 1 and cases[0].reason == "test"


async def test_ticket_foreign_key_and_defaults(session_factory):
    async with session_factory() as session, session.begin():
        ticket = Ticket(
            guild_id=55,
            opener_id=66,
            category="support",
            title="Need help",
            description="Details",
            status="open",
        )
        session.add(ticket)
        await session.flush()
        ticket_id = ticket.id
    async with session_factory() as session:
        saved = await session.get(Ticket, ticket_id)
    assert saved is not None
    assert saved.status == "open"
    assert saved.channel_id is None
