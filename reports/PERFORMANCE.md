# Performance Benchmark — Baseline vs Refactored

Generated: 2026-12-28T14:28:47.353865+00:00

## Methodology

- Python 3.12.0 on Windows-10-10.0.19045-SP0
- Iterations per sequential scenario: 30 (local processing: 100).
- Simulated Telegram API latency: 10.0 ms per mock API call; local pass uses 0 ms.
- Both versions ran identical updates against the same mock Telegram API; no real Telegram calls were made.
- Primary scenarios use a fresh `user_id` per operation so membership cache is never hit.
- Local mean/P95 use 0 ms mock API latency. Process CPU is measured with `time.process_time()`; peak memory is Python `tracemalloc` peak for the run.
- The sequential error counts are observed exceptions from the benchmark runner. Scenario outcomes (including denied membership) are not counted as benchmark errors.
- The simulated E2E section includes mock API sleeps plus local handler work; it is not a prediction of real Telegram/Vercel latency.
- Serverless cold start and real Telegram network latency are not measured here (live deployment required).

## Sequential Scenarios

| Scenario | Version | API calls/op | Simulated E2E mean (ms) | E2E P95 (ms) | Local mean (ms, 0ms mock) | Local P95 (ms) | Process CPU (ms/op) | Peak traced KiB | Errors | Speedup | Improvement |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| start_bot | baseline | 5.00 | 54.26 | 55.17 | 0.171 | 0.209 | 0.312 | 25.8 | 0 | - | - |
| start_bot | new | 5.00 | 22.69 | 23.18 | 0.924 | 1.369 | 1.094 | 23.2 | 0 | 2.39x | 58.2% |
| open_subject_menu | baseline | 5.00 | 53.93 | 54.77 | 0.170 | 0.304 | 0.312 | 21.9 | 0 | - | - |
| open_subject_menu | new | 5.00 | 22.53 | 23.21 | 0.911 | 1.302 | 1.094 | 23.0 | 0 | 2.39x | 58.2% |
| membership_verification | baseline | 2.00 | 21.48 | 21.96 | 0.065 | 0.114 | 0.312 | 22.6 | 0 | - | - |
| membership_verification | new | 5.00 | 22.92 | 23.47 | 0.916 | 1.338 | 0.938 | 23.7 | 0 | 0.94x | -6.7% |
| forward_one_lecture | baseline | 2.00 | 22.27 | 22.90 | 0.712 | 1.026 | 1.094 | 46.3 | 0 | - | - |
| forward_one_lecture | new | 6.00 | 33.16 | 34.09 | 0.900 | 1.220 | 1.250 | 24.9 | 0 | 0.67x | -48.9% |
| forward_multiple_lectures | baseline | 4.00 | 43.69 | 44.62 | 0.681 | 0.907 | 0.938 | 46.5 | 0 | - | - |
| forward_multiple_lectures | new | 6.00 | 33.07 | 33.85 | 0.933 | 1.292 | 1.094 | 26.3 | 0 | 1.32x | 24.3% |

### API Calls Breakdown per Operation

**start_bot**
- baseline: get_chat_member=4.00, reply_to=1.00
- new: get_chat_member=4.00, reply_to=1.00

**open_subject_menu**
- baseline: get_chat_member=4.00, reply_to=1.00
- new: get_chat_member=4.00, reply_to=1.00

**membership_verification**
- baseline: get_chat_member=1.00, send_message=1.00
- new: get_chat_member=4.00, send_message=1.00

**forward_one_lecture**
- baseline: forward_message=1.00, reply_to=1.00
- new: forward_message=1.00, get_chat_member=4.00, reply_to=1.00

**forward_multiple_lectures**
- baseline: forward_message=3.00, reply_to=1.00
- new: forward_messages=1.00, get_chat_member=4.00, reply_to=1.00

## Concurrent User Requests

- Scenario: `open_subject_menu`, 8 concurrent users × 5 batches, simulated latency 10.0 ms/call.

| Version | Mean latency (ms) | P50 (ms) | P95 (ms) | P99 (ms) | Mean batch wall (ms) | Throughput (req/s) |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 53.91 | 53.99 | 55.11 | 55.44 | 58.88 | 135.9 |
| new | 26.12 | 25.62 | 31.66 | 33.35 | 32.15 | 248.8 |

Speedup (mean latency): **2.06x**, improvement: **51.6%**, throughput ratio: **1.83x**.

## Membership Cache — Repeat User

Subject button 'خوارزميات عملي 📈' pressed 10 times by the same user (new engine cache TTL=60s)

| Version | API calls/op | Mean latency (ms) | P50 (ms) | Improvement |
|---|---:|---:|---:|---:|
| baseline | 5.00 | 53.75 | 53.56 | - |
| new | 1.40 | 12.09 | 10.85 | 77.5% |

## Local Initialization (Not Serverless Cold Start)

`build_engine()` local median: **5.23 ms** (mean 5.59 ms, p95 7.50 ms over 20 builds).
This measures Python data loading/validation and handler registration on this machine, not Vercel cold start.
The benchmark records per-scenario local response mean/P95, CPU time, traced-memory peak, and errors in the table above and raw JSON. `tracemalloc` does not include all native-library or process RSS memory.

Raw numbers: `reports/benchmark.json`.
