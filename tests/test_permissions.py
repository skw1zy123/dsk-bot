from types import SimpleNamespace

import discord
import pytest

from nexus.core.errors import UserFacingError
from nexus.core.permissions import ensure_assignable_role, is_staff


def test_staff_access_from_configured_role_or_manage_guild():
    guild = SimpleNamespace(owner_id=1)
    member = SimpleNamespace(
        id=2,
        guild=guild,
        guild_permissions=discord.Permissions.none(),
        roles=[SimpleNamespace(id=7)],
    )
    assert is_staff(member, [7])
    member.roles = []
    member.guild_permissions = discord.Permissions(manage_guild=True)
    assert is_staff(member)


def test_public_role_panel_rejects_administrative_role():
    role = SimpleNamespace(
        is_default=lambda: False,
        managed=False,
        permissions=discord.Permissions(administrator=True),
        __ge__=lambda self, other: False,
    )
    guild = SimpleNamespace(me=SimpleNamespace(top_role=object()))
    with pytest.raises(UserFacingError):
        ensure_assignable_role(guild, role)
