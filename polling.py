"""Local long-polling entry point (development / fallback only).

Production traffic on Vercel is served by the serverless Flask webhook in
`app.py` -> `csbot.webhook:app`. Run this file only with a development/test
bot token while the production webhook is untouched.
"""

from __future__ import annotations

import logging
import sys

from csbot.config import ConfigurationError, load_settings
from csbot.data_io import DataIntegrityError
from csbot.engine import build_engine
from csbot.logging_config import setup_logging


def run() -> int:
    try:
        settings = load_settings()
        logger = setup_logging((settings.bot_token, settings.webhook_secret))
        engine = build_engine(settings, threaded=True, logger=logger)
    except (ConfigurationError, DataIntegrityError) as exc:
        print(f"Startup failed: {exc}", file=sys.stderr)
        return 1

    logger.info("bot_started", extra={"event": "bot_started", "mode": "polling"})
    try:
        engine.bot.polling()
    except KeyboardInterrupt:  # pragma: no cover - interactive only
        logger.info("bot_stopped", extra={"event": "bot_stopped", "mode": "polling"})
    return 0


if __name__ == "__main__":
    logging.captureWarnings(True)
    raise SystemExit(run())
