from __future__ import annotations

import pytest
from telebot import apihelper

from conftest import FakeTelegramError
from csbot.errors import ErrorKind, classify_error, get_error_code, get_retry_after


def test_error_code_and_retry_after_extraction():
    err = FakeTelegramError("Too Many Requests", error_code=429, retry_after=3.5)
    assert get_error_code(err) == 429
    assert get_retry_after(err) == 3.5

    plain = FakeTelegramError("no json", error_code=None)
    assert get_error_code(plain) is None
    assert get_retry_after(plain) is None

    weird = RuntimeError("boom")
    weird.result_json = {"parameters": {"retry_after": "soon"}}
    assert get_retry_after(weird) is None
    weird.result_json = {"parameters": None}
    assert get_retry_after(weird) is None


@pytest.mark.parametrize(
    "description,code,expected",
    [
        ("Too Many Requests: retry after 5", 429, ErrorKind.RATE_LIMIT),
        ("Unauthorized", 401, ErrorKind.INVALID_CONFIG),
        ("Not Found", 404, ErrorKind.INVALID_CONFIG),
        ("Forbidden: bot was blocked by the user", 403, ErrorKind.PERMISSION),
        ("Bad Request: message to forward not found", 400, ErrorKind.MISSING_MESSAGE),
        ("Bad Request: MESSAGE_ID_INVALID", 400, ErrorKind.MISSING_MESSAGE),
        ("Bad Request: message can't be forwarded", 400, ErrorKind.MISSING_MESSAGE),
        ("Bad Request: message cannot be forwarded", 400, ErrorKind.MISSING_MESSAGE),
        ("Bad Request: message not found", 400, ErrorKind.MISSING_MESSAGE),
        ("Bad Request: chat not found", 400, ErrorKind.PERMISSION),
        ("Bad Request: something else", 400, ErrorKind.UNKNOWN),
        ("Internal Server Error", 502, ErrorKind.NETWORK),
        ("Bad Gateway", 500, ErrorKind.NETWORK),
    ],
)
def test_classify_telegram_errors(description, code, expected):
    err = FakeTelegramError(description, error_code=code)
    assert classify_error(err) == expected


def test_classify_network_errors():
    assert classify_error(ConnectionError("reset")) == ErrorKind.NETWORK
    assert classify_error(TimeoutError("slow")) == ErrorKind.NETWORK
    assert classify_error(OSError("socket")) == ErrorKind.NETWORK

    class ReadTimeout(Exception):
        pass

    assert classify_error(ReadTimeout("timed out")) == ErrorKind.NETWORK
    assert classify_error(ValueError("unexpected")) == ErrorKind.UNKNOWN


def test_real_api_telegram_exception_is_classified():
    exc = apihelper.ApiTelegramException(
        "forwardMessage",
        "Bad Request: message to forward not found",
        {
            "ok": False,
            "error_code": 400,
            "description": "Bad Request: message to forward not found",
        },
    )
    assert get_error_code(exc) == 400
    assert classify_error(exc) == ErrorKind.MISSING_MESSAGE

    rate = apihelper.ApiTelegramException(
        "sendMessage",
        "Too Many Requests",
        {
            "ok": False,
            "error_code": 429,
            "description": "Too Many Requests",
            "parameters": {"retry_after": 2},
        },
    )
    assert classify_error(rate) == ErrorKind.RATE_LIMIT
    assert get_retry_after(rate) == 2.0
