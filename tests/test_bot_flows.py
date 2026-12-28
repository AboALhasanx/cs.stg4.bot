from __future__ import annotations

import random
from types import SimpleNamespace

from telebot.types import Update

from conftest import CHANNEL_IDS, FakeTelegramError, make_update, send_text
from csbot.engine import build_engine


def keyboard_rows(markup):
    rows = markup.keyboard if hasattr(markup, "keyboard") else markup.to_dict()["keyboard"]
    return [
        [b["text"] if isinstance(b, dict) else b.text for b in row]
        for row in rows
    ]


def fresh(fake):
    fake.calls.clear()
    fake.membership_calls.clear()


def get_catalog(engine):
    return engine.catalog


def test_start_member_gets_welcome_and_main_keyboard(engine, fake_telegram):
    send_text(engine, "/start")
    assert len(fake_telegram.membership_calls) == 4
    assert len(fake_telegram.replies) == 1
    reply = fake_telegram.replies[0]
    catalog = get_catalog(engine)
    assert reply["text"] == catalog["messages"]["welcome"]
    assert reply["kwargs"]["parse_mode"] == "HTML"
    assert keyboard_rows(reply["kwargs"]["reply_markup"]) == catalog["courses"]["term1"]["main_menu"]
    assert fake_telegram.forwards == []


def test_start_command_with_bot_username_supported(engine, fake_telegram):
    send_text(engine, "/start@cs_stg4_bot")
    assert len(fake_telegram.replies) == 1


def test_start_non_member_gets_subscription_message(engine, fake_telegram):
    fake_telegram.member_status = "left"
    send_text(engine, "/start", first_name="Zaid")
    assert len(fake_telegram.replies) == 0
    assert len(fake_telegram.sends) == 1
    expected = get_catalog(engine)["messages"]["not_member"].format(first_name="Zaid")
    assert fake_telegram.sends[0]["text"] == expected
    assert fake_telegram.sends[0]["chat_id"] == 42
    assert "Zaid" in fake_telegram.sends[0]["text"]


def test_partial_membership_denied(engine, fake_telegram):
    def side_effect(channel, user_id):
        return SimpleNamespace(status="member" if channel != "@cs_stg4_deleted" else "kicked")

    fake_telegram.member_side_effect = side_effect
    send_text(engine, "/start")
    assert len(fake_telegram.replies) == 0
    assert len(fake_telegram.sends) == 1


def test_membership_check_failure_is_distinct_from_non_member(engine, fake_telegram):
    fake_telegram.member_error = ConnectionError("network down")
    send_text(engine, "/start")
    assert len(fake_telegram.sends) == 0
    assert len(fake_telegram.replies) == 1
    assert fake_telegram.replies[0]["text"] == get_catalog(engine)["messages"]["membership_check_failed"]


def test_term_navigation_and_subject_menus(engine, fake_telegram):
    catalog = get_catalog(engine)

    send_text(engine, "/term1")
    assert fake_telegram.replies[-1]["text"] == catalog["messages"]["choose_from"]
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term1"]["main_menu"]

    subject = catalog["courses"]["term1"]["subjects"][1]  # algo_lab
    send_text(engine, subject["title"], update_id=2)
    assert fake_telegram.replies[-1]["text"] == catalog["messages"]["choose_from"]
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == subject["keyboard"]

    send_text(engine, "ارجع الى المواد ⬅️", update_id=3)
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term1"]["main_menu"]

    send_text(engine, "الكورس الثاني", update_id=4)
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term2"]["main_menu"]

    send_text(engine, "/term2", update_id=5)
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term2"]["main_menu"]

    term2_subject = catalog["courses"]["term2"]["subjects"][0]  # english
    send_text(engine, term2_subject["title"], update_id=6)
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == term2_subject["keyboard"]

    send_text(engine, "ارجع الى المواد ◀️", update_id=7)
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term2"]["main_menu"]

    send_text(engine, "الرجوع الى الكورس الأول ⬅", update_id=8)
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term1"]["main_menu"]

    send_text(engine, "القائمة الرئيسية", update_id=9)
    assert fake_telegram.replies[-1]["text"] == catalog["messages"]["main_menu"]
    assert keyboard_rows(fake_telegram.replies[-1]["kwargs"]["reply_markup"]) == catalog["courses"]["term1"]["main_menu"]

    send_text(engine, "خروج من التقييم", update_id=10)
    assert fake_telegram.replies[-1]["text"] == catalog["messages"]["main_menu"]

    assert all(r["kwargs"].get("parse_mode") == "HTML" for r in fake_telegram.replies)


def test_navigation_requires_membership(engine, fake_telegram):
    fake_telegram.member_status = "left"
    for text in ["/term1", "/term2", "خوارزميات عملي 📈", "ارجع الى المواد ⬅️", "القائمة الرئيسية"]:
        fresh(fake_telegram)
        send_text(engine, text)
        assert fake_telegram.replies == [], text
        assert len(fake_telegram.sends) == 1, text


def test_about_has_no_membership_gate(engine, fake_telegram):
    catalog = get_catalog(engine)
    send_text(engine, "/about")
    send_text(engine, "🪧 عن البوت 🪧", update_id=2)
    assert fake_telegram.membership_calls == []
    assert len(fake_telegram.replies) == 2
    assert all(r["text"] == catalog["messages"]["about"] for r in fake_telegram.replies)
    assert all(r["kwargs"]["parse_mode"] == "HTML" for r in fake_telegram.replies)


def test_rating_prompt_and_responses(engine, fake_telegram, settings):
    catalog = get_catalog(engine)
    engine._rng = random.Random(1)

    send_text(engine, "/rating")
    send_text(engine, "تقييم البوت", update_id=2)
    assert fake_telegram.membership_calls == []
    prompt = catalog["rating"]["prompt"]
    expected_rows = [[o] for o in catalog["rating"]["options"]] + [[catalog["rating"]["exit_button"]]]
    assert len(fake_telegram.replies) == 2
    for reply in fake_telegram.replies:
        assert reply["text"] == prompt
        assert reply["kwargs"]["parse_mode"] == "HTML"
        assert keyboard_rows(reply["kwargs"]["reply_markup"]) == expected_rows

    fresh(fake_telegram)
    send_text(engine, "جيد 👍🙂", update_id=3, user_id=55, first_name="Hasan", username="hasan")
    assert fake_telegram.membership_calls == []
    assert len(fake_telegram.sends) == 2
    admin, user = fake_telegram.sends
    assert admin["chat_id"] == settings.admin_id
    assert "Hasan" in admin["text"] and "@hasan" in admin["text"] and "جيد 👍🙂" in admin["text"]
    assert user["chat_id"] == 55
    assert user["text"] in catalog["rating"]["responses"]["ok"]
    assert keyboard_rows(user["kwargs"]["reply_markup"]) == catalog["courses"]["term1"]["main_menu"]

    fresh(fake_telegram)
    send_text(engine, "تحجي صدك 🦦؟", update_id=4, username=None)
    assert fake_telegram.sends[0]["text"].find("@غير معروف") != -1
    assert fake_telegram.sends[1]["text"] == catalog["rating"]["responses"]["special"]

    fresh(fake_telegram)
    send_text(engine, "الله على الروقان ✨😌", update_id=5)
    assert fake_telegram.sends[1]["text"] in catalog["rating"]["responses"]["good"]

    fresh(fake_telegram)
    send_text(engine, "🎖🏆 واحد عراق 😶‍🌫✋🏻", update_id=6)
    assert fake_telegram.sends[1]["text"] in catalog["rating"]["responses"]["very_good"]


def test_rating_admin_failure_does_not_block_user_reply(engine, fake_telegram, settings):
    def side_effect(chat_id, text, kwargs):
        if chat_id == settings.admin_id:
            raise FakeTelegramError("Forbidden: bot was blocked by the user", error_code=403)

    fake_telegram.send_side_effect = side_effect
    send_text(engine, "عاش يسطا 👀🔥")
    user_sends = [c for c in fake_telegram.calls if c["type"] == "send_message" and c["chat_id"] == 42]
    assert len(user_sends) == 1


def test_single_content_forward_old_channel(engine, fake_telegram):
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert len(fake_telegram.membership_calls) == 4
    assert fake_telegram.forwards == [
        {
            "type": "forward_message",
            "chat_id": 42,
            "from_chat_id": CHANNEL_IDS["cs_stg4_deleted"],
            "message_id": 44,
            "kwargs": {},
        }
    ]
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["done_forward"]


def test_single_content_forward_lectures_channel(engine, fake_telegram):
    # algo_theo_adds_lectures -> 12, suffix _lectures -> cs_stg4_onefile
    send_text(engine, "📈 ملحقات عشوائية من السنة السابقة 🕐")
    assert fake_telegram.forwards == [
        {
            "type": "forward_message",
            "chat_id": 42,
            "from_chat_id": CHANNEL_IDS["cs_stg4_onefile"],
            "message_id": 12,
            "kwargs": {},
        }
    ]
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["done_forward"]


def test_table_buttons_forward_pinned_schedule_posts(engine, fake_telegram):
    catalog = get_catalog(engine)
    send_text(engine, "📇 جدول محاضرات الكورس الاول 📇")
    assert fake_telegram.forwards[-1]["from_chat_id"] == CHANNEL_IDS["cs_stg4"]
    assert fake_telegram.forwards[-1]["message_id"] == 39
    assert fake_telegram.replies[-1]["text"] == catalog["messages"]["done_forward"]

    fresh(fake_telegram)
    send_text(engine, "📇 جدول محاضرات الكورس الثاني 📇", update_id=2)
    assert fake_telegram.forwards[-1]["from_chat_id"] == CHANNEL_IDS["cs_stg4"]
    assert fake_telegram.forwards[-1]["message_id"] == 40


def test_content_item_catalog_restores_missing_full_file(engine, fake_telegram):
    send_text(engine, "🌐 المادة في ملف واحد كاملة 📁")
    assert fake_telegram.forwards == [
        {
            "type": "forward_message",
            "chat_id": 42,
            "from_chat_id": CHANNEL_IDS["cs_stg4_deleted"],
            "message_id": 86,
            "kwargs": {},
        }
    ]
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["done_forward"]


def test_inactive_content_item_still_reports_not_posted(engine, fake_telegram):
    send_text(engine, "🐧 اسئلة وحلول 📝")
    assert fake_telegram.forwards == []
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["not_post_yet"]


def test_unauthorized_content_access_blocked(engine, fake_telegram):
    fake_telegram.member_status = "left"
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert fake_telegram.forwards == []
    assert len(fake_telegram.sends) == 1
    assert fake_telegram.sends[0]["text"] == get_catalog(engine)["messages"]["not_member"].format(first_name="Ali")


def test_content_missing_post_error(engine, fake_telegram):
    fake_telegram.forward_error = FakeTelegramError(
        "Bad Request: message to forward not found", error_code=400
    )
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["missing_post"]


def test_content_permission_error(engine, fake_telegram):
    fake_telegram.forward_error = FakeTelegramError(
        "Forbidden: not enough rights to send", error_code=403
    )
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["error_permission"]


def test_content_network_error(engine, fake_telegram):
    fake_telegram.forward_error = ConnectionError("connection reset")
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["error_generic"]


def test_content_rate_limit_without_short_retry(engine, fake_telegram):
    fake_telegram.forward_error = FakeTelegramError(
        "Too Many Requests: retry after 30", error_code=429, retry_after=30
    )
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert len(fake_telegram.forwards) == 1
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["error_rate_limit"]


def test_content_rate_limit_short_retry_succeeds(engine, fake_telegram):
    attempts = []
    sleeps = []
    engine._sleep = sleeps.append

    def side_effect(chat_id, from_chat_id, message_id):
        attempts.append(message_id)
        if len(attempts) == 1:
            raise FakeTelegramError("Too Many Requests", error_code=429, retry_after=0.5)

    fake_telegram.forward_side_effect = side_effect
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert attempts == [44, 44]
    assert sleeps == [0.5]
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["done_forward"]


def test_multiple_posts_forward_uses_forward_messages_in_order(engine, fake_telegram):
    engine.content.command_to_posts["algo_lab_old"] = (44, 46, 45)
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert fake_telegram.forwards == [
        {
            "type": "forward_messages",
            "chat_id": 42,
            "from_chat_id": CHANNEL_IDS["cs_stg4_deleted"],
            "message_ids": [44, 46, 45],
            "kwargs": {},
        }
    ]
    assert len(fake_telegram.replies) == 1
    assert fake_telegram.replies[0]["text"] == get_catalog(engine)["messages"]["done_forward"]


def test_multiple_posts_missing_error(engine, fake_telegram):
    engine.content.command_to_posts["algo_lab_old"] = (44, 46)
    fake_telegram.forward_messages_error = FakeTelegramError(
        "Bad Request: message to forward not found", error_code=400
    )
    send_text(engine, "📈 مادة السنة السابقة 🕐")
    assert fake_telegram.replies[-1]["text"] == get_catalog(engine)["messages"]["missing_post"]


def test_unknown_text_and_unknown_command_ignored(engine, fake_telegram):
    send_text(engine, "hello there")
    send_text(engine, "/doesnotexist", update_id=2)
    assert fake_telegram.calls == []
    assert fake_telegram.membership_calls == []


def test_non_text_update_ignored(engine, fake_telegram):
    payload = {
        "update_id": 50,
        "message": {
            "message_id": 50,
            "date": 1700000000,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Ali"},
            "photo": [{"file_id": "abc", "file_unique_id": "u", "width": 10, "height": 10}],
        },
    }
    engine.process_update(Update.de_json(payload))
    assert fake_telegram.calls == []
    assert fake_telegram.membership_calls == []


def test_membership_positive_cache_used_across_requests(engine, fake_telegram, monkeypatch):
    engine.membership.cache_ttl = 60
    send_text(engine, "/term1")
    assert len(fake_telegram.membership_calls) == 4
    send_text(engine, "/term2", update_id=2)
    assert len(fake_telegram.membership_calls) == 4  # second request served from cache
    assert len(fake_telegram.replies) == 2
