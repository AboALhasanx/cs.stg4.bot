# Initial audit — CS Stage 4 bot

Date: 2026-12-28

## Scope and safety

- Reviewed the Python modules, JSON mappings, requirements, and README.
- Kept the existing `.env` local and ignored by Git. No secret values are recorded here.
- Did not change Telegram polling, the active bot, or its webhook.
- Work is on branch `refactor/engineering`; `main` remains unchanged.
- The original Git version of `main.py` and `config.py` is saved under `baseline/` from commit `d9debf3`.

## Baseline snapshot

Commit: `d9debf3` (`Update config.py`)

Measured from the original `main.py` in that commit:

- 329 lines.
- 65 functions.
- 22 functions named `redirect`.

The original `config.py` in that commit does not parse because its channel ID assignments are blank. The baseline therefore cannot be launched as-is. The original `main.py` can be syntax-checked separately, but live behavior and performance need mock-based tests. No timing or speed claims have been measured.

## Current source findings

- Five Python files parse and compile in the current working tree.
- Both JSON files parse.
- `main.py` has 22 repeated `redirect` functions and 35 message-handler registrations.
- `terms_btn2cmd.json` has 125 entries; `terms_cmd2values.json` has 127 command entries.
- There is one button mapped to an empty command value.
- Three command entries have no button mapping: the separator entry and two `*_adds_lectures` entries.
- 93 command values are `null`; 34 have post IDs. Of the button-linked entries, 91 are `null`.
- No duplicate JSON object keys were found.
- These data checks do not verify that non-null post IDs still exist in Telegram channels.
- Membership checks use hard-coded public channel names and do not cover the file-forwarding handler. Membership API failures are treated as non-membership.
- Forwarding errors are reported as missing/deleted content even when the cause may be a network or permission error.
- The bot starts polling at module import, which blocks isolated handler tests.
- Configuration now loads from environment variables, but it defaults missing IDs to zero and does not fail early on a missing token or channel ID.
- `python-dotenv` is unpinned. Existing README setup instructions still describe editing `config.py` and installing only the Telegram package.
- `git diff --check` reports trailing whitespace on the two UTF-8 `open()` lines because `main.py` uses CRLF and those edited lines are mixed-ending. This is formatting noise, not a Python syntax failure.

## Validation run

- `python -m py_compile config.py main.py global_vars.py term1_keyboard.py term2_keyboard.py`: passed.
- JSON parsing for both mapping files: passed.
- `git diff --check`: reports the line-ending/trailing-whitespace issue noted above.
- No automated behavior tests or realistic performance benchmark exist yet.

## Refactor status (2026-12-28)

- Replaced repeated redirect handlers with a data-driven `csbot/` engine and preserved the original keyboard labels/rows and content IDs.
- Kept text-based routing because the existing UI uses Reply Keyboard buttons; Telegram `callback_data` requires inline buttons and would change the current keyboard interaction. This tradeoff is documented rather than silently changing the UI.
- Removed only the dashed separator entries and the empty button mapping. Kept 93 `null` mappings (content not posted) and all valid legacy mappings.
- Current mapping validation: 0 errors and 5 warnings (3 mapped buttons absent from current menus; 2 commands not linked to a button). These are retained rather than guessed or deleted.
- `python -X utf8 -W ignore -m pytest -q --cov=csbot` passed: 85 tests, 93% line coverage in the latest recorded run. Tests use mocks; no Telegram messages were sent.
- Mock benchmark: see `reports/PERFORMANCE.md`. It uses fixed simulated API delays and a same-machine baseline; it is not a real Telegram or Vercel measurement. Membership protection intentionally adds calls to content routes that were previously unprotected.
- Membership checks now reuse a bounded executor (up to 32 workers, sized for eight concurrent four-channel checks) instead of creating a pool per update. A direct local A/B run showed lower latency/CPU under the tested 1- and 8-user mock workloads; the cap may queue checks above that concurrency and must be measured on Preview.
- Static metrics: see `reports/METRICS.md`. The old `baseline/config.py` is invalid Python because channel assignments are blank and is excluded from parser-based metrics.
- Vercel Flask entrypoint and configuration are present. No deployment, production webhook change, or real Telegram API test has been performed.
- Remaining external checks: safe Preview deployment with a separate test bot, real Telegram connectivity from Vercel, channel permissions/post availability, live cold/warm timings, then explicit approval before Production.

Regenerate reports from the repository root:

```powershell
python -X utf8 -W ignore scripts/benchmark.py
python -X utf8 -W ignore -m pytest -q --cov=csbot --cov-report=json:reports/coverage.json
python -X utf8 -W ignore scripts/metrics.py
```

## Staged work plan

1. Add mapping integrity checks and an isolated mock Telegram API test seam. Keep tests from sending real Telegram messages.
2. Refactor routing and content delivery while preserving current button labels, messages, and post IDs.
3. Apply membership checks consistently and distinguish missing posts from network, permission, and rate-limit failures.
4. Validate required configuration at startup and add structured, secret-safe logs.
5. Run focused tests after each change, then measure local processing with the same mock scenarios before and after. Report only observed numbers.
6. Build the webhook path and deployment configuration only after local tests pass. Do not change the original bot webhook or deploy production without explicit approval.

## Risks and open checks

- Confirm the intended handling of the empty button mapping and the two unlinked `*_adds_lectures` commands before changing mapping data.
- Check real channel permissions and post availability only with a safe test bot or an explicitly approved live check.
- Verify Vercel Hobby limits from current official documentation before choosing the final webhook design.
- The token in the uploaded environment file is not copied into this report or the Git baseline. It is treated only as a local runtime secret.
