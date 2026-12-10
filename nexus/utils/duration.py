"""Parse human-readable durations such as ``1h30m`` or ``2 days``."""

from __future__ import annotations

import re
from datetime import timedelta

_TOKEN = re.compile(r"(\d+)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w)", re.I)
_UNITS = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "d": 86400,
    "day": 86400,
    "days": 86400,
    "w": 604800,
    "week": 604800,
    "weeks": 604800,
}


def parse_duration(value: str) -> timedelta:
    value = value.strip()
    if not value:
        raise ValueError("Enter a duration such as `10m`, `2h` or `1d 6h`.")

    total_seconds = 0
    position = 0
    matches = list(_TOKEN.finditer(value))
    if not matches:
        raise ValueError("Invalid duration. Use values such as `10m`, `2h` or `1d 6h`.")

    for match in matches:
        if value[position : match.start()].strip():
            raise ValueError("Invalid duration. Use values such as `10m`, `2h` or `1d 6h`.")
        amount = int(match.group(1))
        unit = match.group(2).lower()
        total_seconds += amount * _UNITS[unit]
        position = match.end()

    if value[position:].strip() or total_seconds <= 0:
        raise ValueError("Duration must be greater than zero and contain only supported units.")
    return timedelta(seconds=total_seconds)


def humanize_duration(value: timedelta) -> str:
    remaining = int(value.total_seconds())
    if remaining <= 0:
        return "less than a second"

    parts: list[str] = []
    for unit, seconds in (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1)):
        amount, remaining = divmod(remaining, seconds)
        if amount:
            parts.append(f"{amount} {unit}{'' if amount == 1 else 's'}")
    return ", ".join(parts[:2])
