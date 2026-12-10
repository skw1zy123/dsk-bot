from types import SimpleNamespace

from nexus.services.automod import AutoModEngine, detect_content_violations


def config(**overrides):
    defaults = {
        "blocked_terms": ["bad phrase"],
        "allowed_domains": ["example.com"],
        "max_mentions": 4,
        "max_caps_ratio": 0.8,
        "spam_threshold": 5,
        "spam_window_seconds": 8,
        "duplicate_threshold": 3,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_detects_blocked_term_and_unapproved_domain():
    found = detect_content_violations("bad phrase https://malicious.test/path", 0, config())
    assert {item.rule for item in found} == {"blocked_term", "unapproved_link"}


def test_allowed_domain_is_not_flagged():
    found = detect_content_violations("see https://sub.example.com/page", 0, config())
    assert not any(item.rule == "unapproved_link" for item in found)


def test_detects_mentions_caps_and_invite():
    found = detect_content_violations("DISCORD.GG/abc THIS IS VERY LOUD MESSAGE", 5, config())
    assert {item.rule for item in found} >= {"invite_link", "mass_mentions", "excessive_caps"}


def test_engine_detects_rate_and_duplicate_spam():
    engine = AutoModEngine()
    settings = config(blocked_terms=[], allowed_domains=[])
    engine.inspect(1, 2, "same", 0, settings, now=1.0)
    engine.inspect(1, 2, "same", 0, settings, now=2.0)
    violations = engine.inspect(1, 2, "same", 0, settings, now=3.0)
    assert {item.rule for item in violations} >= {"duplicate_message"}
    for index in range(4, 7):
        violations = engine.inspect(1, 2, f"message {index}", 0, settings, now=float(index))
    assert any(item.rule == "spam_rate" for item in violations)
