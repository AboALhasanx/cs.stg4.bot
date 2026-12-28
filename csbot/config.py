"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

try:  # python-dotenv is optional at import time so tests can run without it.
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - exercised only without the dependency
    load_dotenv = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"

CHANNEL_ENV_VARS = {
    "cs_stg4": "CS_STG4_CHANNEL_ID",
    "cs_stg4_onefile": "CS_STG4_ONEFILE_CHANNEL_ID",
    "cs_stg4_deleted": "CS_STG4_DELETED_CHANNEL_ID",
    "cs_apps": "CS_APPS_CHANNEL_ID",
}

REQUIRED_MEMBERSHIP_CHANNELS = (
    "@cs_stg4",
    "@cs_stg4_onefile",
    "@cs_stg4_deleted",
    "@cs_apps",
)


class ConfigurationError(ValueError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    """Validated runtime settings. Secrets are never logged or printed."""

    bot_token: str
    admin_id: int
    log_channel_id: int
    channel_ids: Mapping[str, int]
    data_dir: Path
    telegram_proxy_url: str = ""
    firebase_url: str = ""
    webhook_secret: str = ""
    required_channels: tuple[str, ...] = REQUIRED_MEMBERSHIP_CHANNELS
    membership_cache_ttl: float = 60.0


def _read_required_int(
    env: Mapping[str, str],
    name: str,
    errors: list[str],
    *,
    allow_negative: bool = False,
) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        errors.append(f"{name} is required")
        return 0
    try:
        value = int(raw)
    except ValueError:
        errors.append(f"{name} must be an integer")
        return 0
    if allow_negative:
        if value == 0:
            errors.append(f"{name} cannot be zero")
    elif value <= 0:
        errors.append(f"{name} must be greater than zero")
    return value


def _read_optional_int(env: Mapping[str, str], name: str, errors: list[str]) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return 0
    try:
        return int(raw)
    except ValueError:
        errors.append(f"{name} must be an integer")
        return 0


def load_settings(
    env: Mapping[str, str] | None = None,
    *,
    load_env_file: bool = True,
) -> Settings:
    """Load and validate settings from environment variables.

    Raises:
        ConfigurationError: when required values are missing or malformed.
            Messages list variable names only, never secret values.
    """

    if env is None:
        if load_env_file and load_dotenv is not None:
            load_dotenv(override=False)
        env = os.environ

    errors: list[str] = []

    token = (env.get("BOT_TOKEN") or "").strip()
    if not token:
        errors.append("BOT_TOKEN is required")
    elif token.upper().startswith("PUT_"):
        errors.append("BOT_TOKEN still has the placeholder value")

    admin_id = _read_required_int(env, "ADMIN_ID", errors)
    log_channel_id = _read_optional_int(env, "LOG_CHANNEL_ID", errors)

    channel_ids = {
        key: _read_required_int(env, var_name, errors, allow_negative=True)
        for key, var_name in CHANNEL_ENV_VARS.items()
    }

    raw_data_dir = (env.get("BOT_DATA_DIR") or "").strip()
    data_dir = Path(raw_data_dir) if raw_data_dir else DEFAULT_DATA_DIR

    raw_ttl = (env.get("MEMBERSHIP_CACHE_TTL") or "").strip()
    cache_ttl = 60.0
    if raw_ttl:
        try:
            cache_ttl = float(raw_ttl)
        except ValueError:
            errors.append("MEMBERSHIP_CACHE_TTL must be a number")
        else:
            if cache_ttl < 0:
                errors.append("MEMBERSHIP_CACHE_TTL cannot be negative")

    if errors:
        raise ConfigurationError("Invalid configuration: " + "; ".join(errors))

    return Settings(
        bot_token=token,
        admin_id=admin_id,
        log_channel_id=log_channel_id,
        channel_ids=channel_ids,
        data_dir=data_dir,
        telegram_proxy_url=(env.get("TELEGRAM_PROXY_URL") or "").strip(),
        firebase_url=(env.get("FIREBASE_URL") or "").strip(),
        webhook_secret=(env.get("TELEGRAM_WEBHOOK_SECRET") or "").strip(),
        membership_cache_ttl=cache_ttl,
    )


def validate_webhook_secret(secret: str) -> str:
    """Validate the Telegram webhook secret token."""

    if not secret:
        raise ConfigurationError("TELEGRAM_WEBHOOK_SECRET is required for webhook mode")
    if len(secret) > 256 or any(
        not (ch.isalnum() or ch in "_-") for ch in secret
    ):
        raise ConfigurationError(
            "TELEGRAM_WEBHOOK_SECRET may only contain A-Z, a-z, 0-9, _ and -"
        )
    return secret
