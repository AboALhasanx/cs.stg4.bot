# Software Metrics Report — Baseline vs Refactored

Generated: 2026-12-28T14:30:50.980646+00:00

Tools: `radon 6.0.1` (raw, cyclomatic complexity, maintainability index), Python `ast`/`tokenize` scripts in `scripts/metrics.py` (function count, Sonar-style cognitive complexity, structural duplication, coupling), `pytest-cov` (coverage).

Scope: production Python code only. Baseline = the 4 parseable original modules under `baseline/` (`main.py`, `global_vars.py`, `term1_keyboard.py`, `term2_keyboard.py`); `baseline/config.py` is invalid Python (blank channel assignments) and is excluded from AST/radon analysis. Refactored = `app.py`, `polling.py`, `api/index.py`, and `csbot/*.py`. Tests and benchmark scripts are not counted as production code.

## Summary

| Metric | Baseline | Refactored | Change |
|---|---:|---:|---:|
| Files | 4 | 12 | +8 |
| LOC (total lines) | 790 | 1717 | +927 |
| SLOC (source lines of code) | 667 | 1382 | +715 |
| LLOC (logical lines) | 516 | 1023 | +507 |
| Functions | 89 | 76 | -13 |
| Cyclomatic complexity total | 98 | 349 | +251 |
| Cyclomatic complexity avg / function | 1.58 | 5.06 | +3.48 |
| Cyclomatic complexity max | 9 (baseline/main.py:get_file_command) | 41 (csbot/data_io.py:validate_catalog) | |
| Cognitive complexity total | 44 | 316 | +272 |
| Cognitive complexity avg / function | 0.49 | 4.16 | +3.66 |
| Cognitive complexity max | 15 (baseline/main.py:get_file_command) | 38 (csbot/data_io.py:validate_catalog) | |
| Duplicate function groups | 8 | 1 | -7 |
| Functions in duplicate groups | 69 | 2 | -67 |
| Duplicated SLOC | 414 (68.89%) | 6 (0.45%) | |
| Internal import edges (coupling) | 5 | 16 | +11 |
| Avg fan-out (internal modules imported per module) | 1.25 | 1.33 | +0.08 |
| Avg fan-in | 1.25 | 1.33 | +0.08 |
| Max fan-in | 3 (global_vars) | 3 (csbot.config, csbot.logging_config) | |
| Avg instability | 0.50 | 0.40 | -0.10 |
| Maintainability Index (SLOC-weighted avg, 0–100) | 79.12 (A) | 34.96 (A) | -44.16 |
| Runtime dependencies | 1 | 3 | +2 |
| Dev dependencies (not deployed) | n/a | 3 | |
| Test coverage (line, `csbot` package) | not available (no tests existed) | 93.28% | |

## Notes on definitions and honesty

- **Baseline data**: baseline files are exact copies from commit `d9debf3`. `baseline/config.py` is excluded from static metrics because it is invalid Python (blank channel assignments), and the baseline could not run without the stubbed config used in `scripts/benchmark.py`.
- **Function count**: AST `FunctionDef`/`AsyncFunctionDef` including nested functions. The baseline has 65 functions, 22 of them named `redirect`; the refactored engine replaces them with one table-driven handler.
- **Cyclomatic complexity**: radon average/max over function and method blocks. Baseline inline lambdas and nested closures are not counted as separate blocks by radon, same as refactored code.
- **Cognitive complexity**: SonarSource-style approximation computed by `scripts/metrics.py` (`if/for/while/except/match` nesting, `elif/else`, boolean sequences, ternary, recursion, `break/continue`). It is not a Sonar binary; absolute values are estimates from the documented rules, comparisons are like-for-like using the same visitor.
- **Duplication**: functions with identical normalized token streams (identifiers → `N`, numbers → `0`, strings → `S`, length ≥ 12 tokens). This detects structural clones such as the 22 baseline `redirect` functions, which differ only in the keyboard builder they call. Duplicated SLOC counts all copies in duplicate groups as a share of total function SLOC.
- **Coupling**: internal import graph across production modules (fan-in = modules importing a module, fan-out = internal modules a module imports, instability = Ce/(Ca+Ce)). External library imports are listed in `reports/metrics.json`.
- **Maintainability Index**: radon `mi_visit(code, True)` per file; weighted average uses SLOC weights. Scale: A ≥ 20 (high), B 10–19 (medium), C < 10 (low).
- **Dependency count**: runtime packages in `requirements.txt` (baseline: 1, `pyTelegramBotAPI==4.21.0`); dev tools (`pytest`, `pytest-cov`, `radon`) are in `requirements-dev.txt` and are not deployed.
- **Test coverage**: line coverage of `csbot/` from `pytest --cov=csbot` (see `reports/coverage.json`); the webhook/Werkzeug framework packages are not counted.

## Per-file details

### Baseline

| File | LOC | SLOC | Functions | Avg CC | Max CC | Cognitive total | MI | Rank |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `baseline/main.py` | 329 | 254 | 65 | 1.39 | 9 | 23 | 45.17 | A |
| `baseline/global_vars.py` | 67 | 54 | 0 | 0.00 | 0 | 0 | 100.00 | A |
| `baseline/term1_keyboard.py` | 202 | 184 | 12 | 1.92 | 2 | 11 | 100.00 | A |
| `baseline/term2_keyboard.py` | 192 | 175 | 12 | 1.83 | 2 | 10 | 100.00 | A |

### Refactored

| File | LOC | SLOC | Functions | Avg CC | Max CC | Cognitive total | MI | Rank |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `app.py` | 9 | 1 | 0 | 0.00 | 0 | 0 | 100.00 | A |
| `polling.py` | 38 | 24 | 1 | 3.00 | 3 | 2 | 88.65 | A |
| `api/index.py` | 10 | 6 | 0 | 0.00 | 0 | 0 | 98.44 | A |
| `csbot/__init__.py` | 4 | 2 | 0 | 0.00 | 0 | 0 | 100.00 | A |
| `csbot/config.py` | 162 | 123 | 4 | 9.00 | 19 | 33 | 47.13 | A |
| `csbot/data_io.py` | 371 | 309 | 17 | 6.69 | 41 | 98 | 13.45 | B |
| `csbot/engine.py` | 548 | 463 | 25 | 4.50 | 17 | 93 | 24.27 | A |
| `csbot/errors.py` | 92 | 72 | 5 | 5.80 | 13 | 27 | 51.58 | A |
| `csbot/keyboards.py` | 22 | 12 | 2 | 3.00 | 4 | 3 | 100.00 | A |
| `csbot/logging_config.py` | 93 | 74 | 5 | 3.40 | 5 | 10 | 56.19 | A |
| `csbot/membership.py` | 138 | 107 | 6 | 5.50 | 15 | 25 | 53.81 | A |
| `csbot/webhook.py` | 230 | 189 | 11 | 1.67 | 3 | 25 | 49.11 | A |

## Duplication details

- Baseline: 8 duplicate groups, 69 functions, 414/601 function SLOC (68.89%).
- Refactored: 1 duplicate groups, 2 functions, 6/1321 function SLOC (0.45%).

**Baseline duplicate groups (up to 8 shown):**
- 22 copies × ~4 SLOC — e.g. baseline/main.py:to_term1_menu, baseline/main.py:redirect, baseline/main.py:redirect
- 22 copies × ~2 SLOC — e.g. baseline/main.py:to_term1_menu.respond, baseline/main.py:redirect.respond, baseline/main.py:redirect.respond
- 8 copies × ~16 SLOC — e.g. baseline/term1_keyboard.py:algo_theo_buttons, baseline/term1_keyboard.py:operation_systems_theo_buttons, baseline/term1_keyboard.py:image_process_theo_buttons
- 6 copies × ~13 SLOC — e.g. baseline/term1_keyboard.py:web_prog_buttons, baseline/term1_keyboard.py:operation_systems_lab_buttons, baseline/term1_keyboard.py:image_process_lab_buttons
- 5 copies × ~12 SLOC — e.g. baseline/term1_keyboard.py:algo_lab_buttons, baseline/term1_keyboard.py:computer_security_lab_buttons, baseline/term1_keyboard.py:dis_systems_lab_buttons
- 2 copies × ~4 SLOC — e.g. baseline/main.py:redirect, baseline/main.py:redirect
- 2 copies × ~2 SLOC — e.g. baseline/main.py:redirect.respond, baseline/main.py:redirect.respond
- 2 copies × ~2 SLOC — e.g. baseline/main.py:respond_to_rating, baseline/main.py:return_to_main_menu.respond

**Refactored duplicate groups (up to 8 shown):**
- 2 copies × ~3 SLOC — e.g. csbot/membership.py:MembershipChecker.clear_cache, csbot/webhook.py:UpdateDeduplicator.clear

## Coupling details (refactored)

| Module | Fan-in | Fan-out | Instability |
|---|---:|---:|---:|
| `api.index` | 0 | 1 | 1.0 |
| `app` | 0 | 1 | 1.0 |
| `csbot` | 0 | 0 | 0.0 |
| `csbot.config` | 3 | 0 | 0.0 |
| `csbot.data_io` | 2 | 0 | 0.0 |
| `csbot.engine` | 2 | 6 | 0.75 |
| `csbot.errors` | 2 | 0 | 0.0 |
| `csbot.keyboards` | 1 | 0 | 0.0 |
| `csbot.logging_config` | 3 | 0 | 0.0 |
| `csbot.membership` | 1 | 1 | 0.5 |
| `csbot.webhook` | 2 | 3 | 0.6 |
| `polling` | 0 | 4 | 1.0 |

## Dependencies

- Runtime (3): Flask, pyTelegramBotAPI, python-dotenv
- Baseline runtime (1): pyTelegramBotAPI==4.21.0 (from git commit d9debf3)
- Dev only (3): pytest, pytest-cov, radon

Raw numbers and per-module coupling: `reports/metrics.json`.
