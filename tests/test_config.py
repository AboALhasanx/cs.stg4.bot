from __future__ import annotations

import pytest

from csbot.config import (
    CHANNEL_ENV_VARS,
    ConfigurationError,
    load_settings,
    validate_webhook_secret,
)

VALID_ENV = {
    "BOT_TOKEN": "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi",
    "ADMIN_ID": "12345",
    "LOG_CHANNEL_ID": "-1001234567890",
    "CS_STG4_CHANNEL_ID": "-1001",
    "CS_STG4_ONEFILE_CHANNEL_ID": "-1002",
    "CS_STG4_DELETED_CHANNEL_ID": "-1003",
    "CS_APPS_CHANNEL_ID": "-1004",
    "TELEGRAM_WEBHOOK_SECRET": "abcdefghijklmnop_1234",
}


def load(env):
    return load_settings(env, load_env_file=False)


def test_load_settings_valid():
    settings = load(VALID_ENV)
    assert settings.bot_token == VALID_ENV["BOT_TOKEN"]
    assert settings.admin_id == 12345
    assert settings.log_channel_id == -1001234567890
    assert settings.channel_ids == {
        "cs_stg4": -1001,
        "cs_stg4_onefile": -1002,
        "cs_stg4_deleted": -1003,
        "cs_apps": -1004,
    }
    assert settings.webhook_secret == VALID_ENV["TELEGRAM_WEBHOOK_SECRET"]
    assert settings.membership_cache_ttl == 60.0
    assert list(settings.required_channels) == [
        "@cs_stg4",
        "@cs_stg4_onefile",
        "@cs_stg4_deleted",
        "@cs_apps",
    ]


def test_missing_required_values_are_named_without_values():
    env = {"BOT_TOKEN": "", "ADMIN_ID": "", "CS_STG4_CHANNEL_ID": "secret-channel-value"}
    with pytest.raises(ConfigurationError) as excinfo:
        load(env)
    message = str(excinfo.value)
    for name in ["BOT_TOKEN", "ADMIN_ID", *CHANNEL_ENV_VARS.values()]:
        assert name in message
    assert "secret-channel-value" not in message


def test_placeholder_token_rejected():
    env = {**VALID_ENV, "BOT_TOKEN": "PUT_BOT_TOKEN_HERE"}
    with pytest.raises(ConfigurationError, match="placeholder"):
        load(env)


def test_non_integer_and_non_positive_ids_rejected():
    env = {**VALID_ENV, "ADMIN_ID": "abc", "CS_APPS_CHANNEL_ID": "0"}
    with pytest.raises(ConfigurationError) as excinfo:
        load(env)
    message = str(excinfo.value)
    assert "ADMIN_ID must be an integer" in message
    assert "CS_APPS_CHANNEL_ID cannot be zero" in message


def test_optional_values_and_invalid_ttl():
    env = {**VALID_ENV, "LOG_CHANNEL_ID": "", "MEMBERSHIP_CACHE_TTL": "15.5", "TELEGRAM_PROXY_URL": " socks5://127.0.0.1:9050 "}
    settings = load(env)
    assert settings.log_channel_id == 0
    assert settings.membership_cache_ttl == 15.5
    assert settings.telegram_proxy_url == "socks5://127.0.0.1:9050"

    with pytest.raises(ConfigurationError, match="MEMBERSHIP_CACHE_TTL"):
        load({**VALID_ENV, "MEMBERSHIP_CACHE_TTL": "soon"})
    with pytest.raises(ConfigurationError, match="MEMBERSHIP_CACHE_TTL"):
        load({**VALID_ENV, "MEMBERSHIP_CACHE_TTL": "-1"})


def test_webhook_secret_validation():
    assert validate_webhook_secret("abc_DEF-123") == "abc_DEF-123"
    with pytest.raises(ConfigurationError):
        validate_webhook_secret("")
    with pytest.raises(ConfigurationError):
        validate_webhook_secret("bad secret with spaces")
    with pytest.raises(ConfigurationError):
        validate_webhook_secret("x" * 257)
