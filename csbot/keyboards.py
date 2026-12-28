"""Generic keyboard builders driven by catalog data."""

from __future__ import annotations

from typing import Iterable, Sequence

from telebot.types import KeyboardButton, ReplyKeyboardMarkup


def build_keyboard(rows: Sequence[Sequence[str]]) -> ReplyKeyboardMarkup:
    """Build a resize ReplyKeyboardMarkup from rows of button texts."""

    markup = ReplyKeyboardMarkup(resize_keyboard=True)
    for row in rows:
        buttons = [KeyboardButton(text) for text in row]
        if buttons:
            markup.add(*buttons)
    return markup


def build_rating_keyboard(options: Iterable[str], exit_button: str) -> ReplyKeyboardMarkup:
    return build_keyboard([[text] for text in (*options, exit_button)])
