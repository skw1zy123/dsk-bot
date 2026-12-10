"""Shared permission and Discord role-hierarchy checks."""

from __future__ import annotations

from collections.abc import Iterable

import discord

from nexus.core.errors import UserFacingError


def is_staff(member: discord.Member, staff_role_ids: Iterable[int] = ()) -> bool:
    if member.guild.owner_id == member.id or member.guild_permissions.administrator:
        return True
    if member.guild_permissions.manage_guild or member.guild_permissions.manage_channels:
        return True
    configured = set(staff_role_ids)
    return any(role.id in configured for role in member.roles)


def ensure_actor_can_target(
    guild: discord.Guild,
    actor: discord.Member,
    target: discord.Member,
    required_permission: str,
) -> None:
    if actor.id != guild.owner_id and not actor.guild_permissions.administrator:
        if not getattr(actor.guild_permissions, required_permission, False):
            raise UserFacingError(f"You need the `{required_permission.replace('_', ' ')}` permission.")
    if target.id == guild.owner_id:
        raise UserFacingError("The server owner cannot be moderated by the bot.")
    if target.id == actor.id:
        raise UserFacingError("You cannot apply this action to yourself.")
    if (
        actor.id != guild.owner_id
        and not actor.guild_permissions.administrator
        and actor.top_role <= target.top_role
    ):
        raise UserFacingError("Your top role must be higher than the target member's top role.")


def ensure_member_action(
    guild: discord.Guild,
    actor: discord.Member,
    bot_member: discord.Member | None,
    target: discord.Member,
    required_permission: str,
) -> None:
    ensure_actor_can_target(guild, actor, target, required_permission)
    if bot_member is None:
        raise UserFacingError("I could not verify my server permissions. Please try again shortly.")
    if bot_member.top_role <= target.top_role:
        raise UserFacingError("My highest role must be above the target member's highest role.")
    if not getattr(bot_member.guild_permissions, required_permission, False):
        raise UserFacingError(f"I need the `{required_permission.replace('_', ' ')}` permission.")


def ensure_assignable_role(guild: discord.Guild, role: discord.Role) -> None:
    bot_member = guild.me
    if role.is_default() or role.managed:
        raise UserFacingError("That role cannot be assigned through a public role panel.")
    protected_permissions = (
        "administrator",
        "manage_guild",
        "manage_roles",
        "manage_channels",
        "manage_messages",
        "manage_webhooks",
        "kick_members",
        "ban_members",
        "moderate_members",
        "mention_everyone",
    )
    if any(getattr(role.permissions, permission, False) for permission in protected_permissions):
        raise UserFacingError("Administrative, moderation, and management roles cannot be self-assigned.")
    if bot_member is None or role >= bot_member.top_role:
        raise UserFacingError("The bot's highest role must be above the role being configured.")
