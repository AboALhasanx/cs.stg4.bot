"""Unified membership validation with concurrent checks and a bounded cache."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Sequence

from .errors import classify_error

_MEMBER_STATUSES = frozenset({"member", "administrator", "creator"})


@dataclass(frozen=True)
class MembershipResult:
    is_member: bool
    check_failed: bool = False
    error_kind: str | None = None
    missing_channels: tuple[str, ...] = ()


class MembershipChecker:
    """Checks whether a user is a member of every required channel.

    Positive results are cached for a short TTL to reduce Telegram API calls.
    Negative results and failures are never cached. A shared, bounded executor
    reuses worker threads across requests and supports several concurrent users.
    """

    def __init__(
        self,
        bot,
        channels: Sequence[str],
        *,
        cache_ttl: float = 60.0,
        max_cache_size: int = 1024,
        max_workers: int = 4,
        max_concurrent_checks: int = 8,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.bot = bot
        self.channels = tuple(channels)
        self.cache_ttl = max(0.0, float(cache_ttl))
        self.max_cache_size = max(0, int(max_cache_size))
        self.max_workers = max(1, min(int(max_workers), len(self.channels) or 1))
        self.max_concurrent_checks = max(1, int(max_concurrent_checks))
        self._clock = clock
        self._cache: dict[int, float] = {}
        self._lock = threading.Lock()
        # Reuse a bounded pool across checks for the lifetime of this engine.
        # Leave room for several users to check all channels concurrently; a
        # pool sized only to one user's channel count would serialize requests.
        self._executor = (
            ThreadPoolExecutor(
                max_workers=self.max_workers * self.max_concurrent_checks,
                thread_name_prefix="csbot-membership",
            )
            if len(self.channels) > 1
            else None
        )

    def _cached(self, user_id: int) -> bool:
        if self.cache_ttl <= 0 or self.max_cache_size <= 0:
            return False
        now = self._clock()
        with self._lock:
            expires = self._cache.get(user_id)
            if expires is None:
                return False
            if expires <= now:
                self._cache.pop(user_id, None)
                return False
            return True

    def _store_positive(self, user_id: int) -> None:
        if self.cache_ttl <= 0 or self.max_cache_size <= 0:
            return
        with self._lock:
            if len(self._cache) >= self.max_cache_size and user_id not in self._cache:
                oldest = next(iter(self._cache))
                self._cache.pop(oldest, None)
            self._cache[user_id] = self._clock() + self.cache_ttl

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def _check_channel(self, user_id: int, channel: str) -> tuple[bool, str | None]:
        try:
            member = self.bot.get_chat_member(channel, user_id)
        except Exception as exc:  # API/network failures are not "not a member"
            return False, classify_error(exc).value
        status = getattr(member, "status", None)
        if status is None and isinstance(member, dict):
            status = member.get("status")
        return status in _MEMBER_STATUSES, None

    def check(self, user_id: int) -> MembershipResult:
        if not self.channels:
            return MembershipResult(is_member=True)
        if self._cached(user_id):
            return MembershipResult(is_member=True)

        if len(self.channels) == 1:
            outcomes = [(self.channels[0], *self._check_channel(user_id, self.channels[0]))]
        else:
            # The executor is created once in __init__ and is bounded to the
            # channel count times the concurrent-user allowance; every request
            # still waits for all of its own channel checks.
            assert self._executor is not None
            futures = [
                (channel, self._executor.submit(self._check_channel, user_id, channel))
                for channel in self.channels
            ]
            outcomes = []
            for channel, future in futures:
                try:
                    ok, error_kind = future.result()
                except Exception as exc:  # pragma: no cover - defensive
                    ok, error_kind = False, classify_error(exc).value
                outcomes.append((channel, ok, error_kind))

        failed_kinds = sorted({kind for _, ok, kind in outcomes if not ok and kind})
        if failed_kinds:
            return MembershipResult(
                is_member=False,
                check_failed=True,
                error_kind=",".join(failed_kinds),
            )

        missing = tuple(channel for channel, ok, _ in outcomes if not ok)
        if missing:
            return MembershipResult(is_member=False, missing_channels=missing)

        self._store_positive(user_id)
        return MembershipResult(is_member=True)
