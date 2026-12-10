"""Consistent Discord embed helpers."""

from __future__ import annotations

import discord

SUCCESS = discord.Colour.green()
WARNING = discord.Colour.orange()
ERROR = discord.Colour.red()
INFO = discord.Colour.blurple()


def make_embed(title: str, description: str | None = None, *, colour: discord.Colour = INFO) -> discord.Embed:
    return discord.Embed(
        title=title[:256], description=description, colour=colour, timestamp=discord.utils.utcnow()
    )


def success_embed(title: str, description: str | None = None) -> discord.Embed:
    return make_embed(title, description, colour=SUCCESS)


def error_embed(title: str, description: str | None = None) -> discord.Embed:
    return make_embed(title, description, colour=ERROR)
