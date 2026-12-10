from datetime import timedelta

import pytest

from nexus.utils.duration import humanize_duration, parse_duration


def test_parse_compound_duration():
    assert parse_duration("1h30m") == timedelta(hours=1, minutes=30)
    assert parse_duration("2 days 6 hours") == timedelta(days=2, hours=6)


def test_parse_duration_case_insensitive_and_whitespace():
    assert parse_duration(" 15 MIN ") == timedelta(minutes=15)


@pytest.mark.parametrize("value", ["", "tomorrow", "0s", "1h nope", "-5m", "1.5h"])
def test_rejects_invalid_duration(value):
    with pytest.raises(ValueError):
        parse_duration(value)


def test_humanize_duration():
    assert humanize_duration(timedelta(days=1, hours=2)) == "1 day, 2 hours"
