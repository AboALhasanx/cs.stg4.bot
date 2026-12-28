"""Flask webhook application for serverless deployment."""

from __future__ import annotations

import hmac
import logging
import threading
import time
from collections import OrderedDict
from typing import Callable

from flask import Flask, jsonify, request
from telebot.types import Update

from .config import (
    ConfigurationError,
    Settings,
    load_settings,
    validate_webhook_secret,
)
from .engine import build_engine
from .logging_config import setup_logging


class UpdateDeduplicator:
    """Bounded in-memory TTL cache of processed update IDs.

    This prevents duplicate replies when Telegram retries the same webhook
    update to the same warm serverless instance. It does not persist across
    cold starts by design (no persistent storage in the target deployment).
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 600.0,
        max_size: int = 2048,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.max_size = max(1, int(max_size))
        self._clock = clock
        self._entries: "OrderedDict[int, float]" = OrderedDict()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        while self._entries:
            _, timestamp = next(iter(self._entries.items()))
            if now - timestamp < self.ttl_seconds:
                break
            self._entries.popitem(last=False)

    def reserve(self, update_id: int) -> bool:
        """Return True when the update is new, False when it is a duplicate."""

        now = self._clock()
        with self._lock:
            self._prune(now)
            if update_id in self._entries:
                return False
            self._entries[update_id] = now
            while len(self._entries) > self.max_size:
                self._entries.popitem(last=False)
            return True

    def release(self, update_id: int) -> None:
        """Forget an update reservation after a retryable server failure."""

        with self._lock:
            self._entries.pop(update_id, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def create_app(
    settings: Settings | None = None,
    *,
    engine=None,
    engine_factory: Callable[..., object] | None = None,
    load_settings_fn: Callable[[], Settings] = load_settings,
    logger: logging.Logger | None = None,
) -> Flask:
    """Create the Flask app exposing webhook and health endpoints."""

    app = Flask(__name__)
    state: dict[str, object] = {
        "settings": settings,
        "engine": engine,
        "dedup": UpdateDeduplicator(),
        "lock": threading.Lock(),
        "logger": logger,
    }

    def _get_logger() -> logging.Logger:
        log = state["logger"]
        if log is None:
            current_settings = state["settings"]
            secrets = ()
            if isinstance(current_settings, Settings):
                secrets = (current_settings.bot_token, current_settings.webhook_secret)
            log = setup_logging(secrets)
            state["logger"] = log
        return log  # type: ignore[return-value]

    def _get_settings() -> Settings:
        current = state["settings"]
        if isinstance(current, Settings):
            return current
        existing_engine = state["engine"]
        if existing_engine is not None:
            current = existing_engine.settings  # type: ignore[attr-defined]
        else:
            current = load_settings_fn()
        state["settings"] = current
        return current

    def _get_engine():
        existing = state["engine"]
        if existing is not None:
            return existing
        with state["lock"]:  # type: ignore[attr-defined]
            existing = state["engine"]
            if existing is not None:
                return existing
            current_settings = _get_settings()
            factory = engine_factory or build_engine
            built = factory(current_settings, threaded=False, logger=_get_logger())
            state["engine"] = built
            return built

    @app.get("/")
    @app.get("/health")
    @app.get("/api/health")
    def health():
        return jsonify(status="ok"), 200

    @app.post("/")
    @app.post("/webhook")
    @app.post("/api/webhook")
    @app.post("/api/index")
    def telegram_webhook():
        log = _get_logger()
        try:
            current_settings = _get_settings()
            secret = validate_webhook_secret(current_settings.webhook_secret)
        except ConfigurationError as exc:
            log.error(
                "webhook_configuration_error",
                extra={
                    "event": "webhook_configuration_error",
                    "error_kind": "invalid_config",
                    "detail": str(exc),
                },
            )
            return jsonify(ok=False, error="server_misconfigured"), 500

        provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not provided or not hmac.compare_digest(
            provided.encode("utf-8"), secret.encode("utf-8")
        ):
            log.warning(
                "webhook_unauthorized",
                extra={"event": "webhook_unauthorized", "path": request.path},
            )
            return jsonify(ok=False, error="unauthorized"), 401

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(ok=False, error="invalid_payload"), 400
        update_id = payload.get("update_id")
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            return jsonify(ok=False, error="invalid_update_id"), 400

        dedup: UpdateDeduplicator = state["dedup"]  # type: ignore[assignment]
        if not dedup.reserve(update_id):
            log.info(
                "duplicate_update_ignored",
                extra={
                    "event": "duplicate_update_ignored",
                    "update_id": update_id,
                    "duplicate": True,
                },
            )
            return jsonify(ok=True, duplicate=True), 200

        try:
            current_engine = _get_engine()
            update = Update.de_json(payload)
            if update is None:
                raise ValueError("Update.de_json returned None")
        except Exception as exc:
            dedup.release(update_id)
            log.warning(
                "invalid_update",
                extra={
                    "event": "invalid_update",
                    "update_id": update_id,
                    "error_kind": "invalid_update",
                    "detail": str(exc),
                },
            )
            return jsonify(ok=False, error="invalid_update"), 400

        try:
            current_engine.process_update(update)  # type: ignore[attr-defined]
        except Exception as exc:
            dedup.release(update_id)
            log.error(
                "update_processing_failed",
                extra={
                    "event": "update_processing_failed",
                    "update_id": update_id,
                    "detail": str(exc),
                },
            )
            return jsonify(ok=False, error="processing_failed"), 500

        log.info(
            "update_processed",
            extra={"event": "update_processed", "update_id": update_id},
        )
        return jsonify(ok=True), 200

    return app


# WSGI entry point used by `vercel` and by local WSGI servers.
app = create_app()
