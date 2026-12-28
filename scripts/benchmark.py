"""Local mock-based benchmark: original baseline vs refactored engine.

This script does NOT contact Telegram. It drives both implementations through
the same in-memory Telegram API mock and writes real measured numbers to
`reports/benchmark.json` and `reports/PERFORMANCE.md`.

Two measurements are separated:
- Local processing time: mock API latency is 0 ms.
- Simulated end-to-end time: every mock API call sleeps `--latency-ms`
  (default 10 ms) to model Telegram API round-trip latency. This is simulated
  network latency, not real Telegram latency; live latency and Vercel cold
  start are measured separately after deployment.
"""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import platform
import shutil
import statistics
import sys
import tempfile
import threading
import time
import tracemalloc
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import version as _pkg_version
from pathlib import Path


def _package_version(name: str) -> str:
    try:
        return _pkg_version(name)
    except Exception:
        return "unknown"
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import telebot  # noqa: E402
from telebot.types import Update  # noqa: E402

from csbot.config import Settings  # noqa: E402
from csbot.engine import build_engine  # noqa: E402

BASELINE_DIR = PROJECT_ROOT / "baseline"
DATA_DIR = PROJECT_ROOT / "data"
REPORTS_DIR = PROJECT_ROOT / "reports"

TEST_TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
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

START_TEXT = "/start"
SUBJECT_TEXT = "خوارزميات عملي 📈"
FORWARD_ONE_TEXT = "📈 مادة السنة السابقة 🕐"  # algo_lab_old -> 44 in cs_stg4_deleted
FORWARD_MULTI_TEXT = "📈 مادة السنة السابقة 🕐"  # temp data overrides algo_lab_old -> [44,45,46]


class BenchmarkTelegram:
    """Thread-safe mock Telegram API with optional simulated latency."""

    def __init__(self, *, latency_seconds: float = 0.0, member_status: str = "member"):
        self.latency_seconds = latency_seconds
        self.member_status = member_status
        self._lock = threading.Lock()
        self._calls: Counter[str] = Counter()

    def _api_call(self, name: str):
        if self.latency_seconds > 0:
            time.sleep(self.latency_seconds)
        with self._lock:
            self._calls[name] += 1

    def reset(self):
        with self._lock:
            self._calls.clear()

    @property
    def calls(self) -> Counter[str]:
        with self._lock:
            return Counter(self._calls)

    @property
    def total_calls(self) -> int:
        with self._lock:
            return sum(self._calls.values())

    def attach(self, bot):
        bot.get_chat_member = self.get_chat_member
        bot.reply_to = self.reply_to
        bot.send_message = self.send_message
        bot.forward_message = self.forward_message
        bot.forward_messages = self.forward_messages

    def get_chat_member(self, chat_id, user_id):
        self._api_call("get_chat_member")
        return SimpleNamespace(status=self.member_status)

    def reply_to(self, message, text, **kwargs):
        self._api_call("reply_to")
        return SimpleNamespace(message_id=1)

    def send_message(self, chat_id, text, **kwargs):
        self._api_call("send_message")
        return SimpleNamespace(message_id=1)

    def forward_message(self, chat_id, from_chat_id, message_id, **kwargs):
        self._api_call("forward_message")
        return SimpleNamespace(message_id=message_id)

    def forward_messages(self, chat_id, from_chat_id, message_ids, **kwargs):
        self._api_call("forward_messages")
        return [SimpleNamespace(message_id=mid) for mid in message_ids]


def make_update(update_id: int, text: str, user_id: int) -> Update:
    payload = {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 1700000000,
            "chat": {"id": user_id, "type": "private"},
            "from": {
                "id": user_id,
                "is_bot": False,
                "first_name": "Bench",
                "username": "bench",
            },
            "text": text,
        },
    }
    return Update.de_json(payload)


@contextmanager
def working_directory(path: Path):
    previous = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def load_baseline_module() -> object:
    """Load the untouched original main.py with a stubbed config and polling."""

    stub_config = type(sys)("config")
    stub_config.BOT_TOKEN = TEST_TOKEN
    stub_config.ADMIN_ID = 999
    stub_config.cs_stg4 = CHANNEL_IDS["cs_stg4"]
    stub_config.cs_stg4_onefile = CHANNEL_IDS["cs_stg4_onefile"]
    stub_config.cs_stg4_deleted = CHANNEL_IDS["cs_stg4_deleted"]
    stub_config.cs_apps = CHANNEL_IDS["cs_apps"]

    saved_config = sys.modules.get("config")
    saved_polling = telebot.TeleBot.polling
    saved_path = list(sys.path)
    sys.modules["config"] = stub_config
    telebot.TeleBot.polling = lambda self, *a, **k: None
    sys.path.insert(0, str(BASELINE_DIR))
    try:
        with working_directory(BASELINE_DIR):
            spec = importlib.util.spec_from_file_location(
                "baseline_main_for_benchmark", BASELINE_DIR / "main.py"
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        module.bot.threaded = False
        return module
    finally:
        telebot.TeleBot.polling = saved_polling
        sys.path[:] = saved_path
        if saved_config is not None:
            sys.modules["config"] = saved_config
        else:
            sys.modules.pop("config", None)


def prepare_multiple_data_dir(tmp: Path) -> Path:
    shutil.copy(DATA_DIR / "catalog.json", tmp / "catalog.json")
    shutil.copy(DATA_DIR / "terms_btn2cmd.json", tmp / "terms_btn2cmd.json")
    values = json.loads((DATA_DIR / "terms_cmd2values.json").read_text(encoding="utf-8"))
    values["commands"]["algo_lab_old"] = [44, 45, 46]
    (tmp / "terms_cmd2values.json").write_text(
        json.dumps(values, ensure_ascii=False, indent=4), encoding="utf-8"
    )
    return tmp


def settings_for(data_dir: Path, *, cache_ttl: float = 60.0) -> Settings:
    return Settings(
        bot_token=TEST_TOKEN,
        admin_id=999,
        log_channel_id=0,
        channel_ids=dict(CHANNEL_IDS),
        data_dir=data_dir,
        webhook_secret="benchmark-secret",
        required_channels=CHANNEL_USERNAMES,
        membership_cache_ttl=cache_ttl,
    )


def quiet_logger():
    import logging

    logger = logging.getLogger("csbot.benchmark")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    logger.setLevel(logging.CRITICAL)
    return logger


class NewEngineRunner:
    def __init__(self, data_dir: Path, fake: BenchmarkTelegram, *, cache_ttl: float = 60.0):
        self.engine = build_engine(
            settings_for(data_dir, cache_ttl=cache_ttl),
            threaded=False,
            logger=quiet_logger(),
            sleep=lambda seconds: time.sleep(seconds),
        )
        fake.attach(self.engine.bot)

    def process_update(self, update: Update):
        self.engine.process_update(update)


class BaselineRunner:
    def __init__(self, module, data_dir: Path, fake: BenchmarkTelegram):
        self.module = module
        self.data_dir = data_dir
        self.module.bot.threaded = False
        fake.attach(self.module.bot)

    def process_update(self, update: Update):
        self.module.bot.process_new_updates([update])


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * pct / 100.0
    lower = int(k)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = k - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def summarize_latencies_ms(latencies_s: list[float]) -> dict[str, float]:
    ms = [v * 1000.0 for v in latencies_s]
    return {
        "mean": statistics.fmean(ms),
        "p50": percentile(ms, 50),
        "p95": percentile(ms, 95),
        "p99": percentile(ms, 99),
        "min": min(ms),
        "max": max(ms),
    }


def configure_fake_for_scenario(fake: BenchmarkTelegram, scenario: str):
    fake.member_status = "left" if scenario == "membership_verification" else "member"


def scenario_text(scenario: str) -> str:
    return {
        "start_bot": START_TEXT,
        "open_subject_menu": SUBJECT_TEXT,
        "membership_verification": START_TEXT,
        "forward_one_lecture": FORWARD_ONE_TEXT,
        "forward_multiple_lectures": FORWARD_MULTI_TEXT,
    }[scenario]


def run_sequential(
    runner,
    fake: BenchmarkTelegram,
    scenario: str,
    *,
    iterations: int,
    warmup: int,
    latency_ms: float,
    data_dir: Path,
    user_id_start: int,
    update_id_start: int,
    unique_users: bool = True,
) -> dict:
    text = scenario_text(scenario)
    configure_fake_for_scenario(fake, scenario)
    fake.latency_seconds = latency_ms / 1000.0
    next_user = user_id_start
    next_update = update_id_start

    with working_directory(data_dir):
        for _ in range(warmup):
            fake.reset()
            update = make_update(next_update, text, next_user if unique_users else user_id_start)
            next_update += 1
            if unique_users:
                next_user += 1
            runner.process_update(update)

        fake.reset()
        latencies: list[float] = []
        call_counts: list[Counter] = []
        errors = 0
        tracemalloc.start()
        cpu_start = time.process_time()
        for _ in range(iterations):
            user_id = next_user if unique_users else user_id_start
            if unique_users:
                next_user += 1
            update = make_update(next_update, text, user_id)
            next_update += 1
            fake.reset()
            started = time.perf_counter()
            try:
                runner.process_update(update)
            except Exception:  # pragma: no cover - reported honestly
                errors += 1
            latencies.append(time.perf_counter() - started)
            call_counts.append(fake.calls)
        cpu_elapsed = time.process_time() - cpu_start
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    total_calls = sum(sum(c.values()) for c in call_counts)
    call_breakdown: Counter[str] = Counter()
    for counter in call_counts:
        call_breakdown.update(counter)
    avg_breakdown = {
        name: count / iterations for name, count in sorted(call_breakdown.items())
    }
    return {
        "iterations": iterations,
        "simulated_api_latency_ms": latency_ms,
        "api_calls_per_op": total_calls / iterations,
        "api_calls_breakdown_per_op": avg_breakdown,
        "latency_ms": summarize_latencies_ms(latencies),
        "cpu_ms_per_op": (cpu_elapsed / iterations) * 1000.0,
        "tracemalloc_peak_kib": peak_bytes / 1024.0,
        "errors": errors,
        "error_rate": errors / iterations,
        "next_update_id": next_update,
        "next_user_id": next_user,
    }


def run_concurrent(
    runner,
    fake: BenchmarkTelegram,
    *,
    scenario: str,
    users: int,
    batches: int,
    latency_ms: float,
    data_dir: Path,
    user_id_start: int,
    update_id_start: int,
) -> dict:
    text = scenario_text(scenario)
    configure_fake_for_scenario(fake, scenario)
    fake.latency_seconds = latency_ms / 1000.0
    next_update = update_id_start
    next_user = user_id_start
    errors = 0
    all_latencies: list[float] = []
    wall_times: list[float] = []
    total_calls = 0

    with working_directory(data_dir):
        for _ in range(batches):
            batch_users = []
            batch_updates = []
            for _ in range(users):
                batch_users.append(next_user)
                batch_updates.append(make_update(next_update, text, next_user))
                next_update += 1
                next_user += 1
            barrier = threading.Barrier(users)
            latencies: list[float | None] = [None] * users

            def worker(index: int):
                nonlocal errors
                barrier.wait()
                started = time.perf_counter()
                try:
                    runner.process_update(batch_updates[index])
                except Exception:
                    errors += 1
                latencies[index] = time.perf_counter() - started

            fake.reset()
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(users)]
            wall_start = time.perf_counter()
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            wall_times.append(time.perf_counter() - wall_start)
            total_calls += fake.total_calls
            all_latencies.extend(v for v in latencies if v is not None)

    total_requests = users * batches
    return {
        "users_per_batch": users,
        "batches": batches,
        "total_requests": total_requests,
        "simulated_api_latency_ms": latency_ms,
        "api_calls_per_op": total_calls / total_requests if errors == 0 else None,
        "latency_ms": summarize_latencies_ms(all_latencies),
        "batch_wall_ms": {
            "mean": statistics.fmean(w * 1000.0 for w in wall_times),
            "min": min(w * 1000.0 for w in wall_times),
            "max": max(w * 1000.0 for w in wall_times),
        },
        "throughput_ops_per_sec": total_requests / sum(wall_times),
        "errors": errors,
        "error_rate": errors / total_requests,
        "next_update_id": next_update,
        "next_user_id": next_user,
    }


def compare(baseline: dict, new: dict) -> dict:
    old_mean = baseline["latency_ms"]["mean"]
    new_mean = new["latency_ms"]["mean"]
    speedup = old_mean / new_mean if new_mean else None
    improvement = ((old_mean - new_mean) / old_mean * 100.0) if old_mean else None
    return {
        "speedup_e2e": speedup,
        "improvement_percent_e2e": improvement,
        "old_new_calls_per_op_ratio": (
            baseline["api_calls_per_op"] / new["api_calls_per_op"]
            if new["api_calls_per_op"]
            else None
        ),
    }


def measure_engine_build_ms(repetitions: int = 20) -> dict:
    timings = []
    settings = settings_for(DATA_DIR)
    for _ in range(repetitions):
        started = time.perf_counter()
        build_engine(settings, threaded=False, logger=quiet_logger(), sleep=lambda s: None)
        timings.append((time.perf_counter() - started) * 1000.0)
    return {
        "description": "Local build_engine() time (loads and validates data once, registers handlers)",
        "repetitions": repetitions,
        "mean_ms": statistics.fmean(timings),
        "p50_ms": percentile(timings, 50),
        "p95_ms": percentile(timings, 95),
        "min_ms": min(timings),
        "max_ms": max(timings),
    }


def markdown_table(results: dict) -> str:
    lines = [
        "| Scenario | Version | API calls/op | Simulated E2E mean (ms) | E2E P95 (ms) | Local mean (ms, 0ms mock) | Local P95 (ms) | Process CPU (ms/op) | Peak traced KiB | Errors | Speedup | Improvement |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, data in results["scenarios"].items():
        if name == "concurrent_user_requests":
            continue
        for label in ("baseline", "new"):
            row = data[label]
            lat = row["latency_ms"]
            local = row["local_processing_latency_ms"]
            comp = data["comparison"]
            speedup = "-" if label == "baseline" else f"{comp['speedup_e2e']:.2f}x"
            improvement = (
                "-"
                if label == "baseline"
                else f"{comp['improvement_percent_e2e']:.1f}%"
            )
            call_str = (
                f"{row['api_calls_per_op']:.2f}"
                if row["api_calls_per_op"] is not None
                else "n/a"
            )
            lines.append(
                f"| {name} | {label} | {call_str} | {lat['mean']:.2f} | {lat['p95']:.2f} | "
                f"{local['mean']:.3f} | {local['p95']:.3f} | {row['local_cpu_ms_per_op']:.3f} | "
                f"{row['tracemalloc_peak_kib']:.1f} | {row['errors']} | {speedup} | {improvement} |"
            )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--local-iterations", type=int, default=100)
    parser.add_argument("--latency-ms", type=float, default=10.0)
    parser.add_argument("--concurrent-users", type=int, default=8)
    parser.add_argument("--concurrent-batches", type=int, default=5)
    args = parser.parse_args()

    print("Loading baseline module (with mocked config and no polling)...")
    baseline_module = load_baseline_module()

    tmp_dir = Path(tempfile.mkdtemp(prefix="csbot-benchmark-"))
    multi_dir = prepare_multiple_data_dir(tmp_dir)

    scenarios = [
        "start_bot",
        "open_subject_menu",
        "membership_verification",
        "forward_one_lecture",
        "forward_multiple_lectures",
    ]

    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "processor": platform.processor(),
            "telebot_version": _package_version("pyTelegramBotAPI"),
        },
        "methodology": {
            "iterations_per_scenario": args.iterations,
            "local_iterations_per_scenario": args.local_iterations,
            "simulated_api_latency_ms": args.latency_ms,
            "warmup_iterations": 3,
            "notes": [
                "No real Telegram requests are made; both versions call the same in-memory mock.",
                "Simulated E2E latency uses a fixed per-API-call sleep to model Telegram round-trip latency.",
                "Local processing measurements use 0 ms mock latency.",
                "Primary scenarios use a fresh user_id per operation so caches never hit for the new engine.",
                "The membership_verification scenario uses an unsubscribed user sending /start (baseline short-circuits at the first channel; refactored engine checks all four concurrently to distinguish failure from non-membership).",
                "Serverless cold start and real Telegram network latency are not measured by this script.",
            ],
        },
        "scenarios": {},
        "warm_cache_repeat_user": {},
        "engine_build": measure_engine_build_ms(),
        "temp_data_dir": str(multi_dir),
    }

    for scenario in scenarios:
        data_dir = multi_dir if scenario == "forward_multiple_lectures" else DATA_DIR
        print(f"Benchmarking scenario: {scenario}")

        # Simulated E2E (latency > 0)
        baseline_fake = BenchmarkTelegram()
        baseline_runner = BaselineRunner(baseline_module, data_dir, baseline_fake)
        new_fake = BenchmarkTelegram()
        new_runner = NewEngineRunner(data_dir, new_fake)
        old_e2e = run_sequential(
            baseline_runner,
            baseline_fake,
            scenario,
            iterations=args.iterations,
            warmup=3,
            latency_ms=args.latency_ms,
            data_dir=data_dir,
            user_id_start=10_000,
            update_id_start=1,
        )
        new_e2e = run_sequential(
            new_runner,
            new_fake,
            scenario,
            iterations=args.iterations,
            warmup=3,
            latency_ms=args.latency_ms,
            data_dir=data_dir,
            user_id_start=10_000,
            update_id_start=1,
        )

        # Local processing (no simulated latency)
        baseline_local_fake = BenchmarkTelegram()
        baseline_local_runner = BaselineRunner(baseline_module, data_dir, baseline_local_fake)
        new_local_fake = BenchmarkTelegram()
        new_local_runner = NewEngineRunner(data_dir, new_local_fake)
        old_local = run_sequential(
            baseline_local_runner,
            baseline_local_fake,
            scenario,
            iterations=args.local_iterations,
            warmup=3,
            latency_ms=0.0,
            data_dir=data_dir,
            user_id_start=50_000,
            update_id_start=50_000,
        )
        new_local = run_sequential(
            new_local_runner,
            new_local_fake,
            scenario,
            iterations=args.local_iterations,
            warmup=3,
            latency_ms=0.0,
            data_dir=data_dir,
            user_id_start=50_000,
            update_id_start=50_000,
        )

        old_e2e["local_processing_latency_ms"] = old_local["latency_ms"]
        new_e2e["local_processing_latency_ms"] = new_local["latency_ms"]
        old_e2e["local_cpu_ms_per_op"] = old_local["cpu_ms_per_op"]
        new_e2e["local_cpu_ms_per_op"] = new_local["cpu_ms_per_op"]

        results["scenarios"][scenario] = {
            "baseline": old_e2e,
            "new": new_e2e,
            "comparison": compare(old_e2e, new_e2e),
        }

    # Concurrent users scenario
    print("Benchmarking scenario: concurrent_user_requests")
    concurrent_scenario = "open_subject_menu"
    baseline_fake = BenchmarkTelegram()
    baseline_runner = BaselineRunner(baseline_module, DATA_DIR, baseline_fake)
    new_fake = BenchmarkTelegram()
    new_runner = NewEngineRunner(DATA_DIR, new_fake)
    old_concurrent = run_concurrent(
        baseline_runner,
        baseline_fake,
        scenario=concurrent_scenario,
        users=args.concurrent_users,
        batches=args.concurrent_batches,
        latency_ms=args.latency_ms,
        data_dir=DATA_DIR,
        user_id_start=70_000,
        update_id_start=70_000,
    )
    new_concurrent = run_concurrent(
        new_runner,
        new_fake,
        scenario=concurrent_scenario,
        users=args.concurrent_users,
        batches=args.concurrent_batches,
        latency_ms=args.latency_ms,
        data_dir=DATA_DIR,
        user_id_start=70_000,
        update_id_start=70_000,
    )
    results["scenarios"]["concurrent_user_requests"] = {
        "baseline": old_concurrent,
        "new": new_concurrent,
        "comparison": {
            "speedup_e2e": old_concurrent["latency_ms"]["mean"]
            / new_concurrent["latency_ms"]["mean"],
            "improvement_percent_e2e": (
                (old_concurrent["latency_ms"]["mean"] - new_concurrent["latency_ms"]["mean"])
                / old_concurrent["latency_ms"]["mean"]
                * 100.0
            ),
            "throughput_ratio": new_concurrent["throughput_ops_per_sec"]
            / old_concurrent["throughput_ops_per_sec"],
        },
    }

    # Warm-cache repeat-user scenario for /term1 (10 sequential requests, same user)
    print("Benchmarking scenario: warm_cache_repeat_user")
    repeat_count = 10
    baseline_fake = BenchmarkTelegram()
    baseline_runner = BaselineRunner(baseline_module, DATA_DIR, baseline_fake)
    new_fake = BenchmarkTelegram()
    new_runner = NewEngineRunner(DATA_DIR, new_fake, cache_ttl=60.0)
    old_repeat = run_sequential(
        baseline_runner,
        baseline_fake,
        "open_subject_menu",
        iterations=repeat_count,
        warmup=0,
        latency_ms=args.latency_ms,
        data_dir=DATA_DIR,
        user_id_start=42,
        update_id_start=90_000,
        unique_users=False,
    )
    new_repeat = run_sequential(
        new_runner,
        new_fake,
        "open_subject_menu",
        iterations=repeat_count,
        warmup=0,
        latency_ms=args.latency_ms,
        data_dir=DATA_DIR,
        user_id_start=42,
        update_id_start=90_000,
        unique_users=False,
    )
    results["warm_cache_repeat_user"] = {
        "description": "Subject button 'خوارزميات عملي 📈' pressed 10 times by the same user (new engine cache TTL=60s)",
        "requests": repeat_count,
        "baseline": old_repeat,
        "new": new_repeat,
        "comparison": compare(old_repeat, new_repeat),
    }

    REPORTS_DIR.mkdir(exist_ok=True)
    json_path = REPORTS_DIR / "benchmark.json"
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Markdown report
    lines = [
        "# Performance Benchmark — Baseline vs Refactored",
        "",
        f"Generated: {results['generated_at']}",
        "",
        "## Methodology",
        "",
        f"- Python {results['environment']['python']} on {results['environment']['platform']}",
        f"- Iterations per sequential scenario: {args.iterations} (local processing: {args.local_iterations}).",
        f"- Simulated Telegram API latency: {args.latency_ms} ms per mock API call; local pass uses 0 ms.",
        "- Both versions ran identical updates against the same mock Telegram API; no real Telegram calls were made.",
        "- Primary scenarios use a fresh `user_id` per operation so membership cache is never hit.",
        "- Local mean/P95 use 0 ms mock API latency. Process CPU is measured with `time.process_time()`; peak memory is Python `tracemalloc` peak for the run.",
        "- The sequential error counts are observed exceptions from the benchmark runner. Scenario outcomes (including denied membership) are not counted as benchmark errors.",
        "- The simulated E2E section includes mock API sleeps plus local handler work; it is not a prediction of real Telegram/Vercel latency.",
        "- Serverless cold start and real Telegram network latency are not measured here (live deployment required).",
        "",
        "## Sequential Scenarios",
        "",
        markdown_table(results),
        "",
        "### API Calls Breakdown per Operation",
        "",
    ]
    for name, data in results["scenarios"].items():
        if name == "concurrent_user_requests":
            continue
        lines.append(f"**{name}**")
        for label in ("baseline", "new"):
            breakdown = data[label]["api_calls_breakdown_per_op"]
            parts = ", ".join(f"{k}={v:.2f}" for k, v in breakdown.items())
            lines.append(f"- {label}: {parts}")
        lines.append("")

    concurrent = results["scenarios"]["concurrent_user_requests"]
    lines += [
        "## Concurrent User Requests",
        "",
        f"- Scenario: `{concurrent_scenario}`, {args.concurrent_users} concurrent users × {args.concurrent_batches} batches, simulated latency {args.latency_ms} ms/call.",
        "",
        "| Version | Mean latency (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Mean batch wall (ms) | Throughput (req/s) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label in ("baseline", "new"):
        row = concurrent[label]
        lat = row["latency_ms"]
        lines.append(
            f"| {label} | {lat['mean']:.2f} | {lat['p50']:.2f} | {lat['p95']:.2f} | {lat['p99']:.2f} | "
            f"{row['batch_wall_ms']['mean']:.2f} | {row['throughput_ops_per_sec']:.1f} |"
        )
    comp = concurrent["comparison"]
    lines += [
        "",
        f"Speedup (mean latency): **{comp['speedup_e2e']:.2f}x**, improvement: **{comp['improvement_percent_e2e']:.1f}%**, throughput ratio: **{comp['throughput_ratio']:.2f}x**.",
        "",
        "## Membership Cache — Repeat User",
        "",
        results["warm_cache_repeat_user"]["description"],
        "",
        "| Version | API calls/op | Mean latency (ms) | P50 (ms) | Improvement |",
        "|---|---:|---:|---:|---:|",
    ]
    warm = results["warm_cache_repeat_user"]
    for label in ("baseline", "new"):
        row = warm[label]
        improvement = (
            "-" if label == "baseline" else f"{warm['comparison']['improvement_percent_e2e']:.1f}%"
        )
        lines.append(
            f"| {label} | {row['api_calls_per_op']:.2f} | {row['latency_ms']['mean']:.2f} | {row['latency_ms']['p50']:.2f} | {improvement} |"
        )
    build = results["engine_build"]
    lines += [
        "",
        "## Local Initialization (Not Serverless Cold Start)",
        "",
        f"`build_engine()` local median: **{build['p50_ms']:.2f} ms** (mean {build['mean_ms']:.2f} ms, p95 {build['p95_ms']:.2f} ms over {build['repetitions']} builds).",
        "This measures Python data loading/validation and handler registration on this machine, not Vercel cold start.",
        "The benchmark records per-scenario local response mean/P95, CPU time, traced-memory peak, and errors in the table above and raw JSON. `tracemalloc` does not include all native-library or process RSS memory.",
        "",
        "Raw numbers: `reports/benchmark.json`.",
        "",
    ]
    (REPORTS_DIR / "PERFORMANCE.md").write_text("\n".join(lines), encoding="utf-8")
    shutil.rmtree(tmp_dir, ignore_errors=True)
    results["temp_data_dir"] = "(removed)"
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Wrote {json_path} and {REPORTS_DIR / 'PERFORMANCE.md'}")
    print(markdown_table(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
