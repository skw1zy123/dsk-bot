"""Lightweight, useful public commands."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from nexus import __version__
from nexus.utils.embeds import make_embed


class GeneralCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="ping", description="Check NEXUS response latency.")
    async def ping(self, interaction: discord.Interaction) -> None:
        latency_ms = round(self.bot.latency * 1000)
        await interaction.response.send_message(
            f"Pong! Gateway latency: **{latency_ms} ms**.", ephemeral=True
        )

    @app_commands.command(name="about", description="Show NEXUS version and project information.")
    async def about(self, interaction: discord.Interaction) -> None:
        embed = make_embed(
            "NEXUS Discord Management Bot",
            f"Version `{__version__}` · discord.py `{discord.__version__}`\n"
            "Per-server moderation, tickets, safe role panels, welcome, audit routing and custom AutoMod.",
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(GeneralCog(bot))
