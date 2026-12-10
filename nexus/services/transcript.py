"""Safe, self-contained HTML transcript generation for ticket channels."""

from __future__ import annotations

import html
from collections.abc import Iterable

import discord


def render_transcript(messages: Iterable[discord.Message], *, title: str) -> str:
    rows: list[str] = []
    for message in messages:
        author = html.escape(f"{message.author} ({message.author.id})")
        timestamp = html.escape(message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC"))
        content = html.escape(message.content or "[no text content]").replace("\n", "<br>")
        attachments = ""
        if message.attachments:
            items = "".join(
                f'<li><a rel="noreferrer noopener" href="{html.escape(item.url, quote=True)}">'
                f"{html.escape(item.filename)}</a> ({item.size} bytes)</li>"
                for item in message.attachments
            )
            attachments = f"<ul>{items}</ul>"
        rows.append(
            f"<article><header><strong>{author}</strong> <time>{timestamp}</time></header>"
            f"<p>{content}</p>{attachments}</article>"
        )
    safe_title = html.escape(title)
    body = "\n".join(rows) if rows else "<p>No messages were available for this transcript.</p>"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{safe_title}</title><style>body{{font:15px system-ui;max-width:900px;margin:2rem auto;padding:0 1rem;"
        "background:#111827;color:#e5e7eb}}article{border-bottom:1px solid #374151;padding:1rem 0}"
        "header{color:#93c5fd}time{font-size:.85em;color:#9ca3af;margin-left:.5rem}"
        "a{color:#60a5fa}</style></head><body>"
        f"<h1>{safe_title}</h1>{body}</body></html>"
    )
