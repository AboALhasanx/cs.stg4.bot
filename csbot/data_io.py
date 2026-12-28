"""Data integrity helpers and loaders for catalog/content JSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import CHANNEL_ENV_VARS

CHANNEL_MARKERS = (
    ("_full", "cs_stg4"),
    ("_lectures", "cs_stg4_onefile"),
    ("_old", "cs_stg4_deleted"),
    ("_app", "cs_apps"),
)

CATALOG_FILE = "catalog.json"
BUTTON_COMMAND_FILE = "terms_btn2cmd.json"
COMMAND_POSTS_FILE = "terms_cmd2values.json"
CONTENT_ITEMS_FILE = "content_items.json"


class DataIntegrityError(ValueError):
    """Raised when catalog or content mapping data is inconsistent."""


def load_json_strict(path: Path) -> Any:
    """Load JSON and reject duplicate object keys."""

    def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DataIntegrityError(f"Duplicate key in {path.name}: {key!r}")
            result[key] = value
        return result

    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise DataIntegrityError(f"Cannot read data file {path}: {exc}") from exc
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates)
    except json.JSONDecodeError as exc:
        raise DataIntegrityError(f"Invalid JSON in {path}: {exc}") from exc


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DataIntegrityError(message)


def channel_key_for_command(command: str) -> str | None:
    """Resolve a command to a channel key using the original suffix rules."""

    for marker, channel_key in CHANNEL_MARKERS:
        if marker in command:
            return channel_key
    return None


def _valid_action(action: Any, course_names: set[str], global_scope: bool) -> bool:
    if not isinstance(action, dict):
        return False
    kind = action.get("action")
    if kind in {"welcome", "about", "rating", "main_menu"}:
        return True
    if kind == "menu":
        return action.get("menu") in course_names
    if kind == "forward" and not global_scope:
        return action.get("channel") in {key for _, key in CHANNEL_MARKERS} and (
            isinstance(action.get("post_id"), int)
            and not isinstance(action.get("post_id"), bool)
            and action["post_id"] > 0
        )
    return False


def validate_catalog(catalog: Any) -> None:
    _require(isinstance(catalog, dict), "catalog root must be an object")

    messages = catalog.get("messages")
    _require(isinstance(messages, dict), "catalog.messages must be an object")
    required_messages = (
        "choose_from",
        "welcome",
        "not_member",
        "main_menu",
        "done_forward",
        "not_post_yet",
        "missing_post",
        "membership_check_failed",
        "error_generic",
        "error_permission",
        "error_rate_limit",
        "about",
    )
    for key in required_messages:
        _require(
            isinstance(messages.get(key), str) and bool(messages[key]),
            f"catalog.messages.{key} must be a non-empty string",
        )

    rating = catalog.get("rating")
    _require(isinstance(rating, dict), "catalog.rating must be an object")
    options = rating.get("options")
    _require(
        isinstance(options, list) and options and all(isinstance(o, str) and o for o in options),
        "catalog.rating.options must be a non-empty list of strings",
    )
    exit_button = rating.get("exit_button")
    _require(isinstance(exit_button, str) and bool(exit_button), "rating.exit_button is required")
    _require(
        isinstance(rating.get("prompt"), str) and bool(rating["prompt"]),
        "rating.prompt is required",
    )
    _require(
        isinstance(rating.get("admin_message"), str) and bool(rating["admin_message"]),
        "rating.admin_message is required",
    )
    categories = rating.get("categories")
    responses = rating.get("responses")
    _require(isinstance(categories, dict), "rating.categories must be an object")
    _require(isinstance(responses, dict), "rating.responses must be an object")
    for option in options:
        category = categories.get(option, rating.get("default_category"))
        _require(category in responses, f"rating response missing for category {category!r}")
    for category, value in responses.items():
        if isinstance(value, list):
            _require(
                bool(value) and all(isinstance(item, str) and item for item in value),
                f"rating.responses.{category} must be a non-empty list of strings",
            )
        else:
            _require(
                isinstance(value, str) and bool(value),
                f"rating.responses.{category} must be a non-empty string",
            )

    courses = catalog.get("courses")
    _require(
        isinstance(courses, dict) and bool(courses),
        "catalog.courses must be a non-empty object",
    )
    course_names = set(courses)
    starting_menu = catalog.get("starting_menu")
    _require(starting_menu in course_names, "catalog.starting_menu must name a course")

    commands = catalog.get("commands")
    _require(isinstance(commands, dict), "catalog.commands must be an object")
    for name, action in commands.items():
        _require(bool(name), "command name cannot be empty")
        _require(
            _valid_action(action, course_names, global_scope=True),
            f"Invalid command action for /{name}",
        )

    global_buttons = catalog.get("global_buttons")
    _require(isinstance(global_buttons, dict), "catalog.global_buttons must be an object")
    for text, action in global_buttons.items():
        _require(isinstance(text, str) and bool(text), "global button text cannot be empty")
        _require(
            _valid_action(action, course_names, global_scope=True),
            f"Invalid global button action for {text!r}",
        )

    subject_titles: set[str] = set()
    action_texts = set(global_buttons)
    for course_name, course in courses.items():
        _require(isinstance(course, dict), f"course {course_name!r} must be an object")
        main_menu = course.get("main_menu")
        _require(
            isinstance(main_menu, list)
            and main_menu
            and all(
                isinstance(row, list)
                and row
                and all(isinstance(text, str) and text for text in row)
                for row in main_menu
            ),
            f"course {course_name!r} main_menu must be a non-empty matrix of strings",
        )
        actions = course.get("actions", {})
        _require(isinstance(actions, dict), f"course {course_name!r} actions must be an object")
        for text, action in actions.items():
            _require(isinstance(text, str) and bool(text), "course action text cannot be empty")
            _require(
                _valid_action(action, course_names, global_scope=False),
                f"Invalid action for {text!r} in course {course_name!r}",
            )
            _require(
                text not in action_texts,
                f"Duplicate action text across catalog: {text!r}",
            )
            action_texts.add(text)

        subjects = course.get("subjects")
        _require(
            isinstance(subjects, list) and bool(subjects),
            f"course {course_name!r} subjects must be a non-empty list",
        )
        for subject in subjects:
            _require(isinstance(subject, dict), "subject entry must be an object")
            title = subject.get("title")
            _require(isinstance(title, str) and bool(title), "subject title is required")
            _require(title not in subject_titles, f"Duplicate subject title: {title!r}")
            subject_titles.add(title)
            keyboard = subject.get("keyboard")
            _require(
                isinstance(keyboard, list)
                and keyboard
                and all(
                    isinstance(row, list)
                    and row
                    and all(isinstance(text, str) and text for text in row)
                    for row in keyboard
                ),
                f"Invalid keyboard for subject {title!r}",
            )

    conflicts = subject_titles & action_texts
    _require(not conflicts, f"Subject titles conflict with actions: {sorted(conflicts)!r}")


def load_catalog(data_dir: Path) -> dict[str, Any]:
    catalog = load_json_strict(Path(data_dir) / CATALOG_FILE)
    validate_catalog(catalog)
    return catalog


class ContentStore:
    """Immutable button -> command -> post IDs mapping loaded once."""

    def __init__(
        self,
        button_to_command: dict[str, str],
        command_to_posts: dict[str, tuple[int, ...] | None],
        command_to_channel_keys: dict[str, str] | None = None,
    ):
        self.button_to_command = button_to_command
        self.command_to_posts = command_to_posts
        self.command_to_channel_keys = command_to_channel_keys or {}

    def command_for_button(self, text: str) -> str | None:
        return self.button_to_command.get(text)

    def posts_for(self, command: str) -> tuple[int, ...] | None:
        return self.command_to_posts.get(command)

    def channel_key_for(self, command: str) -> str | None:
        return self.command_to_channel_keys.get(command)


def _valid_post_id(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def load_content(data_dir: Path) -> ContentStore:
    data_dir = Path(data_dir)
    raw_buttons = load_json_strict(data_dir / BUTTON_COMMAND_FILE)
    _require(isinstance(raw_buttons, dict), "terms_btn2cmd.json must be an object")
    button_to_command: dict[str, str] = {}
    for text, command in raw_buttons.items():
        _require(isinstance(text, str) and text.strip(), "Button text cannot be empty")
        _require(
            isinstance(command, str) and command.strip(),
            f"Button {text!r} must map to a non-empty command",
        )
        button_to_command[text] = command

    raw_values = load_json_strict(data_dir / COMMAND_POSTS_FILE)
    _require(
        isinstance(raw_values, dict) and isinstance(raw_values.get("commands"), dict),
        "terms_cmd2values.json must contain a 'commands' object",
    )
    command_to_posts: dict[str, tuple[int, ...] | None] = {}
    for command, value in raw_values["commands"].items():
        _require(isinstance(command, str) and command.strip(), "Command name cannot be empty")
        if value is None:
            command_to_posts[command] = None
        elif isinstance(value, list):
            _require(bool(value), f"Command {command!r} has an empty post list")
            _require(
                all(_valid_post_id(item) for item in value),
                f"Command {command!r} has invalid post IDs",
            )
            command_to_posts[command] = tuple(value)
        else:
            _require(
                _valid_post_id(value),
                f"Command {command!r} must map to null, a post ID, or a list of post IDs",
            )
            command_to_posts[command] = (value,)

    command_to_channel_keys: dict[str, str] = {}
    items_path = data_dir / CONTENT_ITEMS_FILE
    if items_path.exists():
        raw_items = load_json_strict(items_path)
        _require(isinstance(raw_items, list), "content_items.json must be a list")

        # When the richer item catalog exists, its active flag is authoritative.
        command_to_posts = {command: None for command in command_to_posts}
        known_commands = set(button_to_command.values())
        channel_keys_by_env = {name: key for key, name in CHANNEL_ENV_VARS.items()}
        seen_commands: set[str] = set()

        for index, item in enumerate(raw_items):
            _require(isinstance(item, dict), f"content item {index} must be an object")
            if item.get("active") is not True:
                continue

            post_ids = item.get("message_ids")
            _require(
                isinstance(post_ids, list)
                and bool(post_ids)
                and all(_valid_post_id(post_id) for post_id in post_ids),
                f"active content item {index} must have positive message_ids",
            )
            raw_channel_key = item.get("channel_key")
            channel_key = (
                channel_keys_by_env.get(raw_channel_key)
                if isinstance(raw_channel_key, str)
                else None
            )
            _require(
                channel_key is not None,
                f"active content item {index} has an unknown channel_key",
            )

            command = item.get("command_key")
            if not isinstance(command, str):
                command = None
            if command not in known_commands:
                button_label = item.get("button_label")
                if isinstance(button_label, str):
                    command = button_to_command.get(button_label)
                else:
                    command = None
            if command is None:
                # The file may contain active records for buttons not present in
                # this bot revision. Keep them in the source file, but don't route
                # them until their buttons are added to the catalog.
                continue
            _require(
                command not in seen_commands,
                f"duplicate active content item for command {command!r}",
            )
            seen_commands.add(command)
            command_to_posts[command] = tuple(post_ids)
            command_to_channel_keys[command] = channel_key

    return ContentStore(
        button_to_command,
        command_to_posts,
        command_to_channel_keys,
    )


class IntegrityReport:
    def __init__(self, errors: list[str], warnings: list[str], stats: dict[str, int]):
        self.errors = errors
        self.warnings = warnings
        self.stats = stats

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "stats": dict(self.stats),
        }


def validate_mappings(catalog: dict[str, Any], content: ContentStore) -> IntegrityReport:
    """Cross-check catalog buttons, button mappings, commands, and post IDs."""

    errors: list[str] = []
    warnings: list[str] = []

    keyboard_texts: set[str] = set()
    for course in catalog["courses"].values():
        for row in course["main_menu"]:
            keyboard_texts.update(row)
        for subject in course["subjects"]:
            for row in subject["keyboard"]:
                keyboard_texts.update(row)

    action_texts = set(catalog["global_buttons"])
    for course in catalog["courses"].values():
        action_texts.update(course.get("actions", {}))
    action_texts.update(subject["title"] for c in catalog["courses"].values() for subject in c["subjects"])
    rating = catalog["rating"]
    rating_texts = set(rating["options"]) | {rating["exit_button"]}

    button_map = content.button_to_command
    command_map = content.command_to_posts

    for text in sorted(keyboard_texts):
        if text in action_texts or text in button_map or text in rating_texts:
            continue
        errors.append(f"Displayed button has no route: {text!r}")

    for text in sorted(button_map):
        if text in action_texts or text in rating_texts:
            errors.append(f"Button is mapped both as content and action: {text!r}")
        if text not in keyboard_texts:
            warnings.append(f"Content button not shown in any catalog menu: {text!r}")

    linked_commands = set(button_map.values())
    for command in sorted(linked_commands):
        if command not in command_map:
            errors.append(f"Button command missing from terms_cmd2values.json: {command!r}")
    for command, posts in sorted(command_map.items()):
        if command not in linked_commands:
            warnings.append(f"Command not linked to any button: {command!r}")
        if posts is not None and channel_key_for_command(command) is None:
            errors.append(f"Command with post IDs has no known channel suffix: {command!r}")

    with_content = sum(1 for posts in command_map.values() if posts is not None)
    stats = {
        "buttons_mapped": len(button_map),
        "commands_total": len(command_map),
        "commands_with_content": with_content,
        "commands_null": len(command_map) - with_content,
        "unlinked_commands": len(set(command_map) - linked_commands),
        "orphan_button_mappings": sum(1 for text in button_map if text not in keyboard_texts),
    }
    return IntegrityReport(errors, warnings, stats)


def channel_for_command(
    command: str,
    channel_ids: dict[str, int],
    explicit_channel_key: str | None = None,
) -> int | None:
    key = explicit_channel_key or channel_key_for_command(command)
    if key is None:
        return None
    return channel_ids.get(key)
