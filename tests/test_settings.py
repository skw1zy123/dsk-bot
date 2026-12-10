from pydantic import SecretStr

from nexus.config.settings import Settings


def test_database_url_is_normalized_and_ids_are_parsed():
    settings = Settings(
        DISCORD_TOKEN="test-token",
        DATABASE_URL="sqlite:///./data/test.db",
        TEST_GUILD_IDS="123, 456,123",
        OWNER_IDS="789",
        _env_file=None,
    )
    assert settings.discord_token == SecretStr("test-token")
    assert settings.database_url == "sqlite+aiosqlite:///./data/test.db"
    assert settings.test_guild_ids == (123, 456)
    assert settings.owner_ids == (789,)
