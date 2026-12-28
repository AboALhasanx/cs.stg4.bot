"""Structured JSON logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Iterable

_TOKEN_PATTERN = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")

_EXTRA_FIELDS = (
    "event",
    "update_id",
    "user_id",
    "chat_id",
    "action",
    "command",
    "channel_id",
    "post_id",
    "error_kind",
    "error_code",
    "retry_after",
    "duration_ms",
    "mode",
    "status",
    "path",
    "duplicate",
    "detail",
)


class SecretRedactor:
    """Replaces known secret values and token-shaped substrings."""

    def __init__(self, secrets: Iterable[str] = ()):
        self._secrets = tuple(s for s in secrets if s and len(s) >= 4)

    def redact(self, text: str) -> str:
        result = text
        for secret in self._secrets:
            result = result.replace(secret, "<redacted>")
        return _TOKEN_PATTERN.sub("<redacted>", result)


class JsonFormatter(logging.Formatter):
    def __init__(self, redactor: SecretRedactor | None = None):
        super().__init__()
        self.redactor = redactor or SecretRedactor()

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": self.redactor.redact(record.getMessage()),
        }
        for field in _EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["error"] = self.redactor.redact(self.formatException(record.exc_info))
        line = json.dumps(payload, ensure_ascii=False, default=str)
        return self.redactor.redact(line)


def setup_logging(
    secrets: Iterable[str] = (),
    *,
    level: int = logging.INFO,
    logger_name: str = "csbot",
) -> logging.Logger:
    """Configure the package logger once with JSON output."""

    logger = logging.getLogger(logger_name)
    logger.setLevel(level)
    redactor = SecretRedactor(secrets)
    formatter = JsonFormatter(redactor)

    existing = [h for h in logger.handlers if getattr(h, "_csbot_handler", False)]
    if existing:
        for handler in existing:
            handler.setFormatter(formatter)
        return logger

    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    handler._csbot_handler = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    logger.propagate = False
    return logger
