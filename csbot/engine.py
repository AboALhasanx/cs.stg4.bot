"""Data-driven Telegram bot engine."""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import telebot
from telebot import apihelper

from .config import Settings
from .data_io import (
    ContentStore,
    DataIntegrityError,
    channel_for_command,
    load_catalog,
    load_content,
    validate_mappings,
)
from .errors import (
    ErrorKind,
    classify_error,
    get_error_code,
    get_retry_after,
)
from .keyboards import build_keyboard, build_rating_keyboard
from .logging_config import setup_logging
from .membership import MembershipChecker

_MEMBERSHIP_PROTECTED_KINDS = frozenset(
    {"welcome", "menu", "forward", "content"}
)


@dataclass(frozen=True)
class Route:
    kind: str
    menu: str | None = None
    keyboard_rows: tuple[tuple[str, ...], ...] | None = None
    message_key: str = "choose_from"
    channel_key: str | None = None
    post_id: int | None = None
    command: str | None = None
    category: str | None = None


def _rows_tuple(rows: list[list[str]]) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(row) for row in rows)


class BotEngine:
    """Registers handlers on a TeleBot instance and dispatches updates."""

    def __init__(
        self,
        bot,
        settings: Settings,
        catalog: dict[str, Any],
        content: ContentStore,
        *,
        membership: MembershipChecker | None = None,
        logger: logging.Logger | None = None,
        rng: random.Random | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_rate_limit_wait: float = 2.0,
    ):
        self.bot = bot
        self.settings = settings
        self.catalog = catalog
        self.content = content
        self.messages: dict[str, str] = catalog["messages"]
        self.rating: dict[str, Any] = catalog["rating"]
        self.menu_rows: dict[str, tuple[tuple[str, ...], ...]] = {
            name: _rows_tuple(course["main_menu"])
            for name, course in catalog["courses"].items()
        }
        self.starting_menu: str = catalog["starting_menu"]
        self._logger = logger or logging.getLogger("csbot.engine")
        self._rng = rng or random.Random()
        self._sleep = sleep
        self._max_rate_limit_wait = max_rate_limit_wait
        self.membership = membership or MembershipChecker(
            bot,
            settings.required_channels,
            cache_ttl=settings.membership_cache_ttl,
        )

        self.text_routes: dict[str, Route] = {}
        self.command_routes: dict[str, Route] = {}
        self._keyboards: dict[tuple, Any] = {}
        self._keyboards_lock = threading.Lock()
        self._build_routes()
        self._register_handlers()

    # ------------------------------------------------------------------
    # Route construction
    # ------------------------------------------------------------------
    def _menu_route(self, menu: str, message_key: str = "choose_from") -> Route:
        return Route(
            kind="menu",
            menu=menu,
            keyboard_rows=self.menu_rows[menu],
            message_key=message_key,
        )

    def _route_from_action(self, action: dict[str, Any]) -> Route:
        kind = action["action"]
        if kind == "welcome":
            return Route(kind="welcome", menu=self.starting_menu)
        if kind == "menu":
            return self._menu_route(action["menu"])
        if kind == "main_menu":
            return self._menu_route(self.starting_menu, message_key="main_menu")
        if kind == "about":
            return Route(kind="about")
        if kind == "rating":
            return Route(kind="rating")
        if kind == "forward":
            return Route(
                kind="forward",
                channel_key=action["channel"],
                post_id=action["post_id"],
            )
        raise DataIntegrityError(f"Unsupported action kind in catalog: {kind!r}")

    def _add_text_route(self, text: str, route: Route) -> None:
        if text in self.text_routes:
            raise DataIntegrityError(f"Duplicate text route in catalog: {text!r}")
        self.text_routes[text] = route

    def _build_routes(self) -> None:
        for name, action in self.catalog["commands"].items():
            self.command_routes[name] = self._route_from_action(action)

        for text, action in self.catalog["global_buttons"].items():
            self._add_text_route(text, self._route_from_action(action))

        for course in self.catalog["courses"].values():
            for text, action in course.get("actions", {}).items():
                self._add_text_route(text, self._route_from_action(action))
            for subject in course["subjects"]:
                self._add_text_route(
                    subject["title"],
                    Route(
                        kind="menu",
                        menu=None,
                        keyboard_rows=_rows_tuple(subject["keyboard"]),
                    ),
                )

        categories = self.rating["categories"]
        default_category = self.rating.get("default_category", "very_good")
        for option in self.rating["options"]:
            self._add_text_route(
                option,
                Route(
                    kind="rating_option",
                    category=categories.get(option, default_category),
                ),
            )

        for text, command in self.content.button_to_command.items():
            self._add_text_route(
                text,
                Route(kind="content", command=command),
            )

        # Subject menu routes need their course name for back/menu actions; the
        # keyboard data itself is fixed per subject.
        for name, course in self.catalog["courses"].items():
            for subject in course["subjects"]:
                route = self.text_routes[subject["title"]]
                if route.menu is None:
                    self.text_routes[subject["title"]] = Route(
                        kind="menu",
                        menu=name,
                        keyboard_rows=route.keyboard_rows,
                        message_key="choose_from",
                    )

    # ------------------------------------------------------------------
    # TeleBot registration / dispatch
    # ------------------------------------------------------------------
    def _register_handlers(self) -> None:
        self.bot.message_handler(content_types=["text"])(self._on_message)

    def process_update(self, update) -> None:
        self.bot.process_new_updates([update])

    def _on_message(self, message) -> None:
        text = message.text
        if not text or message.from_user is None or message.chat is None:
            return
        route = self._resolve_route(text)
        if route is None:
            return
        self._logger.info(
            "handling_message",
            extra={
                "event": "handling_message",
                "user_id": message.from_user.id,
                "chat_id": message.chat.id,
                "action": route.kind,
                "command": route.command or route.menu,
            },
        )
        try:
            self._dispatch(route, message)
        except Exception as exc:  # defensive: never crash update processing
            self._log_api_error("handler_failed", exc, message=message)

    def _resolve_route(self, text: str) -> Route | None:
        if text.startswith("/"):
            token = text.split(maxsplit=1)[0]
            command = token[1:].split("@", 1)[0]
            return self.command_routes.get(command)
        return self.text_routes.get(text)

    def _dispatch(self, route: Route, message) -> None:
        if route.kind in _MEMBERSHIP_PROTECTED_KINDS:
            if not self._require_member(message):
                return

        if route.kind == "welcome":
            self._reply(
                message,
                self.messages["welcome"],
                parse_mode="HTML",
                reply_markup=self._keyboard_for_menu(route.menu or self.starting_menu),
            )
        elif route.kind == "menu":
            text = self.messages[route.message_key]
            keyboard = self._keyboard_for_rows(route.keyboard_rows)
            self._reply(message, text, parse_mode="HTML", reply_markup=keyboard)
        elif route.kind == "about":
            self._reply(message, self.messages["about"], parse_mode="HTML")
        elif route.kind == "rating":
            self._reply(
                message,
                self.rating["prompt"],
                parse_mode="HTML",
                reply_markup=self._rating_keyboard(),
            )
        elif route.kind == "rating_option":
            self._handle_rating_option(message, route.category or "very_good")
        elif route.kind == "forward":
            channel_id = self.settings.channel_ids.get(route.channel_key or "")
            if channel_id is None or route.post_id is None:
                self._reply(message, self.messages["not_post_yet"])
                return
            self._deliver(message, channel_id, (route.post_id,), route.channel_key or "")
        elif route.kind == "content":
            self._handle_content(message, route.command or "")
        else:  # pragma: no cover - guarded by catalog validation
            raise DataIntegrityError(f"Unknown route kind: {route.kind!r}")

    # ------------------------------------------------------------------
    # Keyboards (cached; immutable catalog input)
    # ------------------------------------------------------------------
    def _keyboard_for_rows(self, rows: tuple[tuple[str, ...], ...] | None):
        if rows is None:
            raise DataIntegrityError("Menu route is missing keyboard rows")
        key = ("rows", rows)
        with self._keyboards_lock:
            markup = self._keyboards.get(key)
            if markup is None:
                markup = build_keyboard(rows)
                self._keyboards[key] = markup
            return markup

    def _keyboard_for_menu(self, menu: str):
        return self._keyboard_for_rows(self.menu_rows[menu])

    def _rating_keyboard(self):
        key = ("rating",)
        with self._keyboards_lock:
            markup = self._keyboards.get(key)
            if markup is None:
                markup = build_rating_keyboard(
                    self.rating["options"], self.rating["exit_button"]
                )
                self._keyboards[key] = markup
            return markup

    # ------------------------------------------------------------------
    # Membership
    # ------------------------------------------------------------------
    def _require_member(self, message) -> bool:
        user = message.from_user
        result = self.membership.check(user.id)
        if result.check_failed:
            self._logger.error(
                "membership_check_failed",
                extra={
                    "event": "membership_check_failed",
                    "user_id": user.id,
                    "chat_id": message.chat.id,
                    "error_kind": result.error_kind,
                },
            )
            self._reply(message, self.messages["membership_check_failed"])
            return False
        if not result.is_member:
            first_name = getattr(user, "first_name", "") or ""
            text = self.messages["not_member"].format(first_name=first_name)
            self._send(message.chat.id, text)
            return False
        return True

    # ------------------------------------------------------------------
    # Content delivery
    # ------------------------------------------------------------------
    def _handle_content(self, message, command: str) -> None:
        posts = self.content.posts_for(command)
        channel_id = channel_for_command(
            command,
            dict(self.settings.channel_ids),
            self.content.channel_key_for(command),
        )
        if not posts or channel_id is None:
            self._reply(message, self.messages["not_post_yet"])
            return
        self._deliver(message, channel_id, posts, command)

    def _deliver(
        self,
        message,
        channel_id: int,
        post_ids: tuple[int, ...],
        source: str,
    ) -> None:
        chat_id = message.chat.id
        try:
            if len(post_ids) > 1:
                self._call_api(
                    self.bot.forward_messages,
                    chat_id,
                    channel_id,
                    list(post_ids),
                )
            else:
                for post_id in post_ids:
                    self._call_api(
                        self.bot.forward_message,
                        chat_id,
                        channel_id,
                        post_id,
                    )
        except Exception as exc:
            self._log_api_error(
                "forward_failed",
                exc,
                message=message,
                extra={
                    "channel_id": channel_id,
                    "post_id": post_ids[0] if len(post_ids) == 1 else list(post_ids),
                    "command": source,
                },
            )
            self._reply(message, self._error_text(classify_error(exc)))
            return

        self._logger.info(
            "forward_completed",
            extra={
                "event": "forward_completed",
                "user_id": message.from_user.id if message.from_user else None,
                "chat_id": chat_id,
                "channel_id": channel_id,
                "command": source,
            },
        )
        self._reply(message, self.messages["done_forward"])

    def _call_api(self, func: Callable[..., Any], *args: Any) -> Any:
        """Call a Telegram API method, retrying one short rate-limit error."""

        try:
            return func(*args)
        except Exception as exc:
            if classify_error(exc) is not ErrorKind.RATE_LIMIT:
                raise
            retry_after = get_retry_after(exc)
            if retry_after is None or retry_after > self._max_rate_limit_wait:
                raise
            self._logger.warning(
                "rate_limit_retry",
                extra={
                    "event": "rate_limit_retry",
                    "error_kind": ErrorKind.RATE_LIMIT.value,
                    "error_code": get_error_code(exc),
                    "retry_after": retry_after,
                },
            )
            self._sleep(retry_after)
            return func(*args)

    # ------------------------------------------------------------------
    # Rating
    # ------------------------------------------------------------------
    def _handle_rating_option(self, message, category: str) -> None:
        rating_text = message.text
        user = message.from_user
        user_name = getattr(user, "first_name", "") or ""
        username = getattr(user, "username", None) or "غير معروف"

        responses = self.rating["responses"]
        if category == "special" or isinstance(responses.get(category), str):
            response_text = responses[category]
        else:
            response_text = self._rng.choice(responses[category])

        admin_text = self.rating["admin_message"].format(
            user_name=user_name,
            username=username,
            rating=rating_text,
        )
        try:
            self.bot.send_message(self.settings.admin_id, admin_text)
        except Exception as exc:
            self._log_api_error("rating_admin_notify_failed", exc, message=message)

        self._send(
            message.chat.id,
            response_text,
            reply_markup=self._keyboard_for_menu(self.starting_menu),
        )

    # ------------------------------------------------------------------
    # Safe send / logging helpers
    # ------------------------------------------------------------------
    def _reply(self, message, text: str, **kwargs: Any):
        try:
            return self.bot.reply_to(message, text, **kwargs)
        except Exception as exc:
            self._log_api_error("reply_failed", exc, message=message)
            return None

    def _send(self, chat_id: int, text: str, **kwargs: Any):
        try:
            return self.bot.send_message(chat_id, text, **kwargs)
        except Exception as exc:
            self._log_api_error("send_failed", exc, chat_id=chat_id)
            return None

    def _error_text(self, kind: ErrorKind) -> str:
        if kind is ErrorKind.MISSING_MESSAGE:
            return self.messages["missing_post"]
        if kind is ErrorKind.PERMISSION:
            return self.messages["error_permission"]
        if kind is ErrorKind.RATE_LIMIT:
            return self.messages["error_rate_limit"]
        return self.messages["error_generic"]

    def _log_api_error(
        self,
        event: str,
        exc: BaseException,
        *,
        message=None,
        chat_id: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        fields: dict[str, Any] = {
            "event": event,
            "error_kind": classify_error(exc).value,
            "error_code": get_error_code(exc),
            "retry_after": get_retry_after(exc),
            "detail": str(getattr(exc, "description", "") or exc),
        }
        if message is not None:
            fields["chat_id"] = message.chat.id
            if message.from_user is not None:
                fields["user_id"] = message.from_user.id
        if chat_id is not None:
            fields["chat_id"] = chat_id
        if extra:
            fields.update({k: v for k, v in extra.items() if v is not None})
        self._logger.error(event, extra=fields)


def build_engine(
    settings: Settings,
    *,
    threaded: bool = False,
    bot=None,
    membership: MembershipChecker | None = None,
    logger: logging.Logger | None = None,
    rng: random.Random | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> BotEngine:
    """Load data once and build a bot engine.

    Args:
        threaded: TeleBot worker-pool mode. Webhook deployments must use False
            so updates are fully processed before the HTTP response returns.
    """

    if logger is None:
        logger = setup_logging((settings.bot_token, settings.webhook_secret))

    catalog = load_catalog(settings.data_dir)
    content = load_content(settings.data_dir)
    report = validate_mappings(catalog, content)
    if not report.ok:
        raise DataIntegrityError("Invalid mapping data: " + "; ".join(report.errors))
    for warning in report.warnings:
        logger.warning(
            "data_integrity_warning",
            extra={"event": "data_integrity_warning", "detail": warning},
        )

    if bot is None:
        def _on_exception(exc: BaseException) -> bool:
            logger.error(
                "unhandled_handler_error",
                extra={
                    "event": "unhandled_handler_error",
                    "error_kind": classify_error(exc).value,
                    "error_code": get_error_code(exc),
                    "detail": str(exc),
                },
            )
            return True

        bot = telebot.TeleBot(
            settings.bot_token,
            parse_mode=None,
            threaded=threaded,
            exception_handler=_on_exception,
        )

    if settings.telegram_proxy_url:
        apihelper.proxy = {
            "http": settings.telegram_proxy_url,
            "https": settings.telegram_proxy_url,
        }

    return BotEngine(
        bot,
        settings,
        catalog,
        content,
        membership=membership,
        logger=logger,
        rng=rng,
        sleep=sleep,
    )
