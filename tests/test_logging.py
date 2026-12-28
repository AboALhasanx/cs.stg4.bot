from __future__ import annotations

import io
import json
import logging
import sys

from conftest import TEST_TOKEN, FakeTelegramError, send_text
from csbot.engine import build_engine
from csbot.logging_config import JsonFormatter, SecretRedactor, setup_logging


def test_json_formatter_redacts_configured_secrets_and_token_patterns():
    secret = "very-secret-webhook-token"
    formatter = JsonFormatter(SecretRedactor([secret, TEST_TOKEN]))
    try:
        raise RuntimeError(f"request failed for {TEST_TOKEN}")
    except RuntimeError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        "csbot",
        logging.ERROR,
        __file__,
        1,
        "failure with %s",
        (secret,),
        exc_info,
    )
    record.event = "boom"
    record.detail = f"https://api.telegram.org/bot{TEST_TOKEN}/sendMessage?secret={secret}"

    line = formatter.format(record)
    assert secret not in line
    assert TEST_TOKEN not in line
    assert "<redacted>" in line
    data = json.loads(line)
    assert data["event"] == "boom"
    assert data["level"] == "ERROR"
    assert "error" in data


def test_engine_error_log_never_contains_bot_token(engine_settings, fake_telegram):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(
        JsonFormatter(SecretRedactor([engine_settings.bot_token, engine_settings.webhook_secret]))
    )
    logger = logging.getLogger("csbot.redaction-test")
    logger.handlers[:] = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    built = build_engine(engine_settings, threaded=False, logger=logger, sleep=lambda s: None)
    fake_telegram.attach(built.bot)
    fake_telegram.forward_error = FakeTelegramError(
        f"Bad Request: message to forward not found token={engine_settings.bot_token}",
        error_code=400,
    )
    send_text(built, "📈 مادة السنة السابقة 🕐")

    output = stream.getvalue()
    assert engine_settings.bot_token not in output
    assert engine_settings.webhook_secret not in output
    events = [json.loads(line) for line in output.splitlines() if line.strip()]
    error_events = [e for e in events if e.get("event") == "forward_failed"]
    assert len(error_events) == 1
    assert error_events[0]["error_kind"] == "missing_message"
    assert error_events[0]["detail"].find(engine_settings.bot_token) == -1


def test_engine_normal_error_has_structured_fields(engine_settings, fake_telegram):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter(SecretRedactor([engine_settings.bot_token])))
    logger = logging.getLogger("csbot.structured-test")
    logger.handlers[:] = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    built = build_engine(engine_settings, threaded=False, logger=logger, sleep=lambda s: None)
    fake_telegram.attach(built.bot)
    fake_telegram.forward_error = FakeTelegramError("Forbidden: no rights", error_code=403)
    send_text(built, "📈 مادة السنة السابقة 🕐", user_id=77)

    events = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    event_names = {e["event"] for e in events}
    assert "handling_message" in event_names
    assert "forward_failed" in event_names
    failed = next(e for e in events if e["event"] == "forward_failed")
    assert failed["error_kind"] == "permission"
    assert failed["error_code"] == 403
    assert failed["user_id"] == 77
    assert failed["chat_id"] == 77


def test_setup_logging_is_idempotent():
    name = "csbot.test.setup.idempotent"
    setup_logging(("secret-one",), logger_name=name)
    logger = setup_logging(("secret-two",), logger_name=name)
    assert len(logger.handlers) == 1
    for handler in logger.handlers:
        logger.removeHandler(handler)
