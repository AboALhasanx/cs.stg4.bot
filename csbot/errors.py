"""Classification of Telegram API failures."""

from __future__ import annotations

from enum import Enum

try:
    from telebot import apihelper
except ImportError:  # pragma: no cover
    apihelper = None  # type: ignore[assignment]


class ErrorKind(str, Enum):
    MISSING_MESSAGE = "missing_message"
    PERMISSION = "permission"
    RATE_LIMIT = "rate_limit"
    INVALID_CONFIG = "invalid_config"
    NETWORK = "network"
    UNKNOWN = "unknown"


def _telegram_exception_types():
    types: tuple[type[BaseException], ...] = ()
    if apihelper is not None and hasattr(apihelper, "ApiTelegramException"):
        types += (apihelper.ApiTelegramException,)
    return types


def get_error_code(exc: BaseException) -> int | None:
    code = getattr(exc, "error_code", None)
    return code if isinstance(code, int) else None


def get_retry_after(exc: BaseException) -> float | None:
    result = getattr(exc, "result_json", None)
    if isinstance(result, dict):
        parameters = result.get("parameters") or {}
        value = parameters.get("retry_after")
        if isinstance(value, (int, float)):
            return float(value)
    return None


def _is_network_error(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    # requests exceptions (without importing requests explicitly)
    for cls in type(exc).__mro__:
        name = cls.__name__
        if name in {"ConnectionError", "Timeout", "ReadTimeout", "ConnectTimeout"}:
            return True
    if apihelper is not None:
        http_exc = getattr(apihelper, "ApiHTTPException", None)
        if http_exc is not None and isinstance(exc, http_exc):
            return True
    return False


def classify_error(exc: BaseException) -> ErrorKind:
    """Map a Telegram/network exception to a stable category."""

    code = get_error_code(exc)
    description = str(getattr(exc, "description", "") or exc).lower()

    if code == 429:
        return ErrorKind.RATE_LIMIT
    if code in (401, 404):
        return ErrorKind.INVALID_CONFIG
    if code == 403:
        return ErrorKind.PERMISSION
    if code == 400:
        missing_markers = (
            "message to forward not found",
            "message_id_invalid",
            "message can't be forwarded",
            "message cannot be forwarded",
            "message not found",
        )
        if any(marker in description for marker in missing_markers):
            return ErrorKind.MISSING_MESSAGE
        config_markers = (
            "chat not found",
            "bot was blocked by the user",
        )
        if any(marker in description for marker in config_markers):
            return ErrorKind.PERMISSION
        return ErrorKind.UNKNOWN
    if code is not None and 500 <= code <= 599:
        return ErrorKind.NETWORK
    if _is_network_error(exc):
        return ErrorKind.NETWORK
    return ErrorKind.UNKNOWN
