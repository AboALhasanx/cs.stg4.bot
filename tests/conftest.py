from __future__ import annotations

import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from telebot.types import Update

from csbot.config import Settings
from csbot.engine import build_engine

TEST_TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
TEST_SECRET = "test-webhook-secret_123"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

CHANNEL_IDS = {
    "cs_stg4": -1001000000001,
    "cs_stg4_onefile": -1001000000002,
    "cs_stg4_deleted": -1001000000003,
    "cs_apps": -1001000000004,
}
CHANNEL_USERNAMES = (
    "@cs_stg4",
    "@cs_stg4_onefile",
    "@cs_stg4_deleted",
    "@cs_apps",
)


class FakeTelegramError(Exception):
    def __init__(
        self,
        description: str,
        *,
        error_code: int | None = None,
        retry_after: float | None = None,
    ):
        super().__init__(description)
        self.description = description
        self.error_code = error_code
        if retry_after is not None:
            self.result_json = {"ok": False, "error_code": error_code, "parameters": {"retry_after": retry_after}}
        else:
            self.result_json = None


class FakeTelegram:
    """In-memory stand-in for the Telegram Bot API methods used by the bot."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls: list[dict] = []
        self.membership_calls: list[tuple[str, int]] = []
        self.member_status = "member"
        self.member_error = None
        self.member_side_effect = None
        self.forward_error = None
        self.forward_side_effect = None
        self.forward_messages_error = None
        self.send_error = None
        self.send_side_effect = None
        self.reply_error = None
        self.latency_seconds = 0.0

    def _maybe_sleep(self):
        if self.latency_seconds > 0:
            import time

            time.sleep(self.latency_seconds)

    def _record(self, call: dict):
        with self.lock:
            self.calls.append(call)

    def attach(self, bot):
        bot.get_chat_member = self.get_chat_member
        bot.reply_to = self.reply_to
        bot.send_message = self.send_message
        bot.forward_message = self.forward_message
        bot.forward_messages = self.forward_messages

    def get_chat_member(self, chat_id, user_id):
        self._maybe_sleep()
        with self.lock:
            self.membership_calls.append((chat_id, user_id))
        if self.member_side_effect is not None:
            return self.member_side_effect(chat_id, user_id)
        if self.member_error is not None:
            raise self.member_error
        return SimpleNamespace(status=self.member_status)

    def reply_to(self, message, text, **kwargs):
        self._maybe_sleep()
        self._record(
            {
                "type": "reply_to",
                "chat_id": message.chat.id,
                "text": text,
                "kwargs": kwargs,
                "message": message,
            }
        )
        if self.reply_error is not None:
            raise self.reply_error
        return SimpleNamespace(message_id=1)

    def send_message(self, chat_id, text, **kwargs):
        self._maybe_sleep()
        self._record(
            {
                "type": "send_message",
                "chat_id": chat_id,
                "text": text,
                "kwargs": kwargs,
            }
        )
        if self.send_side_effect is not None:
            self.send_side_effect(chat_id, text, kwargs)
        if self.send_error is not None:
            raise self.send_error
        return SimpleNamespace(message_id=1)

    def forward_message(self, chat_id, from_chat_id, message_id, **kwargs):
        self._maybe_sleep()
        self._record(
            {
                "type": "forward_message",
                "chat_id": chat_id,
                "from_chat_id": from_chat_id,
                "message_id": message_id,
                "kwargs": kwargs,
            }
        )
        if self.forward_side_effect is not None:
            self.forward_side_effect(chat_id, from_chat_id, message_id)
        if self.forward_error is not None:
            raise self.forward_error
        return SimpleNamespace(message_id=message_id)

    def forward_messages(self, chat_id, from_chat_id, message_ids, **kwargs):
        self._maybe_sleep()
        self._record(
            {
                "type": "forward_messages",
                "chat_id": chat_id,
                "from_chat_id": from_chat_id,
                "message_ids": list(message_ids),
                "kwargs": kwargs,
            }
        )
        if self.forward_messages_error is not None:
            raise self.forward_messages_error
        return [SimpleNamespace(message_id=mid) for mid in message_ids]

    # Convenience views -------------------------------------------------
    @property
    def replies(self) -> list[dict]:
        return [c for c in self.calls if c["type"] == "reply_to"]

    @property
    def sends(self) -> list[dict]:
        return [c for c in self.calls if c["type"] == "send_message"]

    @property
    def forwards(self) -> list[dict]:
        return [c for c in self.calls if c["type"] in {"forward_message", "forward_messages"}]


@pytest.fixture
def settings() -> Settings:
    return Settings(
        bot_token=TEST_TOKEN,
        admin_id=999,
        log_channel_id=0,
        channel_ids=dict(CHANNEL_IDS),
        data_dir=DATA_DIR,
        webhook_secret=TEST_SECRET,
        required_channels=CHANNEL_USERNAMES,
        membership_cache_ttl=0,
    )


@pytest.fixture
def engine_settings(settings) -> Settings:
    return settings


@pytest.fixture
def test_logger() -> logging.Logger:
    logger = logging.getLogger("csbot.tests")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    return logger


@pytest.fixture
def fake_telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def engine(settings, fake_telegram, test_logger):
    built = build_engine(settings, threaded=False, logger=test_logger, sleep=lambda s: None)
    fake_telegram.attach(built.bot)
    return built


def make_update(bot, update_id: int, text: str | None, *, user_id: int = 42,
                first_name: str = "Ali", username: str | None = "ali",
                chat_id: int | None = None):
    message = {
        "message_id": update_id,
        "date": 1700000000,
        "chat": {"id": chat_id if chat_id is not None else user_id, "type": "private"},
        "from": {"id": user_id, "is_bot": False, "first_name": first_name},
        "text": text,
    }
    if username is not None:
        message["from"]["username"] = username
    payload = {"update_id": update_id, "message": message}
    return Update.de_json(payload)


def send_text(engine, text, *, update_id: int = 1, **kwargs):
    engine.process_update(make_update(engine.bot, update_id, text, **kwargs))
