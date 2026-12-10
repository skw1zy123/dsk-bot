"""Content checks and bounded in-memory counters for the custom AutoMod layer."""

from __future__ import annotations

import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

_LINK_RE = re.compile(r"(?:https?://|www\.)[^\s<>()]+", re.IGNORECASE)
_INVITE_RE = re.compile(r"(?:discord\.gg/|discord(?:app)?\.com/invite/)[\w-]+", re.IGNORECASE)
_REPEATED_CHAR_RE = re.compile(r"(.)\1{14,}", re.DOTALL)


@dataclass(frozen=True)
class Violation:
    rule: str
    detail: str


def detect_content_violations(
    content: str,
    mention_count: int,
    settings: Any,
) -> list[Violation]:
    found: list[Violation] = []
    normalized = content.casefold()

    for term in getattr(settings, "blocked_terms", []) or []:
        term = str(term).strip()
        if term and re.search(rf"(?<!\w){re.escape(term.casefold())}(?!\w)", normalized):
            found.append(Violation("blocked_term", f"Matched configured term: {term[:80]}"))
            break

    if _INVITE_RE.search(content):
        found.append(Violation("invite_link", "Discord invite links are not allowed here."))

    allowed_domains = {
        str(domain).casefold().lstrip(".") for domain in (getattr(settings, "allowed_domains", []) or [])
    }
    if allowed_domains:
        for match in _LINK_RE.finditer(content):
            raw_url = match.group(0).rstrip(".,!?;:)")
            parsed = urlparse(raw_url if "://" in raw_url else f"https://{raw_url}")
            host = (parsed.hostname or "").casefold().removeprefix("www.")
            if host and not any(host == domain or host.endswith(f".{domain}") for domain in allowed_domains):
                found.append(Violation("unapproved_link", f"Unapproved link domain: {host[:100]}"))
                break

    max_mentions = int(getattr(settings, "max_mentions", 5))
    if mention_count >= max_mentions:
        found.append(Violation("mass_mentions", f"Message contained {mention_count} mentions."))

    letters = [character for character in content if character.isalpha()]
    if len(letters) >= 12:
        uppercase_ratio = sum(character.isupper() for character in letters) / len(letters)
        if uppercase_ratio >= float(getattr(settings, "max_caps_ratio", 0.8)):
            found.append(
                Violation(
                    "excessive_caps", "Message contains an unusually high proportion of capital letters."
                )
            )

    if _REPEATED_CHAR_RE.search(content):
        found.append(Violation("character_flood", "Message contains a long repeated-character sequence."))

    return found


class AutoModEngine:
    """Short-lived per-user rate and duplicate counters, capped to bound memory."""

    def __init__(self, *, max_keys: int = 20_000) -> None:
        self._messages: dict[tuple[int, int], deque[tuple[float, str]]] = defaultdict(deque)
        self._max_keys = max_keys

    def inspect(
        self,
        guild_id: int,
        user_id: int,
        content: str,
        mention_count: int,
        settings: Any,
        *,
        now: float | None = None,
    ) -> list[Violation]:
        timestamp = time.monotonic() if now is None else now
        key = (guild_id, user_id)
        window = max(1, int(getattr(settings, "spam_window_seconds", 8)))
        messages = self._messages[key]
        normalized = " ".join(content.casefold().split())
        messages.append((timestamp, normalized))
        while messages and timestamp - messages[0][0] > window:
            messages.popleft()

        violations = detect_content_violations(content, mention_count, settings)
        threshold = max(2, int(getattr(settings, "spam_threshold", 5)))
        if len(messages) >= threshold:
            violations.append(
                Violation("spam_rate", f"{len(messages)} messages were sent in {window} seconds.")
            )

        duplicate_threshold = max(2, int(getattr(settings, "duplicate_threshold", 3)))
        duplicates = sum(1 for _, previous in messages if normalized and previous == normalized)
        if duplicates >= duplicate_threshold:
            violations.append(
                Violation("duplicate_message", f"The same message was repeated {duplicates} times.")
            )

        if len(self._messages) > self._max_keys:
            oldest_keys = list(self._messages)[: max(1, len(self._messages) - self._max_keys)]
            for old_key in oldest_keys:
                self._messages.pop(old_key, None)
        return violations
