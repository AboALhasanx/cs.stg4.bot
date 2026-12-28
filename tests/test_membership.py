from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from conftest import CHANNEL_USERNAMES, FakeTelegram, FakeTelegramError
from csbot.membership import MembershipChecker


def test_checks_channels_concurrently_and_requires_all():
    fake = FakeTelegram()
    barrier = threading.Barrier(len(CHANNEL_USERNAMES), timeout=3)

    def side_effect(channel, user_id):
        barrier.wait()
        return SimpleNamespace(status="member")

    fake.member_side_effect = side_effect
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=0)
    result = checker.check(7)
    assert result.is_member and not result.check_failed
    assert len(fake.membership_calls) == 4
    assert {channel for channel, _ in fake.membership_calls} == set(CHANNEL_USERNAMES)


def test_reuses_bounded_executor_across_uncached_checks():
    fake = FakeTelegram()
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=0)
    executor = checker._executor

    assert executor is not None
    assert checker.check(7).is_member
    assert checker.check(8).is_member
    assert checker._executor is executor
    assert len(fake.membership_calls) == 8


def test_shared_executor_allows_concurrent_users_to_check_channels():
    fake = FakeTelegram()
    barrier = threading.Barrier(32, timeout=3)

    def side_effect(channel, user_id):
        barrier.wait()
        return SimpleNamespace(status="member")

    fake.member_side_effect = side_effect
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=0)
    with ThreadPoolExecutor(max_workers=8) as callers:
        results = list(callers.map(checker.check, range(8)))

    assert all(result.is_member for result in results)
    assert len(fake.membership_calls) == 32


def test_non_member_reports_missing_channel_and_is_not_cached():
    fake = FakeTelegram()

    def side_effect(channel, user_id):
        status = "left" if channel == "@cs_apps" else "administrator"
        return SimpleNamespace(status=status)

    fake.member_side_effect = side_effect
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=60)
    first = checker.check(7)
    assert not first.is_member and not first.check_failed
    assert first.missing_channels == ("@cs_apps",)
    second = checker.check(7)
    assert not second.is_member
    assert len(fake.membership_calls) == 8


def test_positive_result_cached_until_ttl_expires():
    fake = FakeTelegram()
    now = [100.0]
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=60, clock=lambda: now[0])
    assert checker.check(7).is_member
    assert len(fake.membership_calls) == 4
    assert checker.check(7).is_member
    assert len(fake.membership_calls) == 4  # cached
    now[0] += 61
    assert checker.check(7).is_member
    assert len(fake.membership_calls) == 8  # expired


def test_cache_is_bounded():
    fake = FakeTelegram()
    now = [0.0]
    checker = MembershipChecker(
        fake, CHANNEL_USERNAMES, cache_ttl=60, max_cache_size=1, clock=lambda: now[0]
    )
    checker.check(1)
    checker.check(2)
    checker.check(1)
    assert len(fake.membership_calls) == 12  # user 1 was evicted by user 2


def test_api_failure_is_check_failed_not_non_member():
    fake = FakeTelegram()
    fake.member_error = ConnectionError("network down")
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=60)
    result = checker.check(7)
    assert not result.is_member
    assert result.check_failed
    assert result.error_kind == "network"
    # failures are never cached
    checker.check(7)
    assert len(fake.membership_calls) == 8


def test_rate_limit_failure_kind_preserved():
    fake = FakeTelegram()
    fake.member_error = FakeTelegramError("Too Many Requests", error_code=429, retry_after=5)
    checker = MembershipChecker(fake, CHANNEL_USERNAMES, cache_ttl=60)
    result = checker.check(7)
    assert result.check_failed and result.error_kind == "rate_limit"
