"""Static software metrics: baseline vs refactored production code.

Measured with installed tools (radon 6.0.1) plus transparent AST/token
analysis in this file. Run after measuring coverage:

    python -m pytest -q --cov=csbot --cov-report=json:reports/coverage.json
    python scripts/metrics.py

Outputs:
    reports/metrics.json
    reports/METRICS.md
"""

from __future__ import annotations

import ast
import io
import json
import re
import tokenize
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from radon.complexity import cc_visit
from radon.metrics import mi_rank, mi_visit
from radon.raw import analyze

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = PROJECT_ROOT / "reports"

# baseline/config.py is excluded: it is not valid Python (blank channel ID
# assignments in commit d9debf3) and cannot be parsed by ast/radon.
BASELINE_FILES = [
    "baseline/main.py",
    "baseline/global_vars.py",
    "baseline/term1_keyboard.py",
    "baseline/term2_keyboard.py",
]

NEW_FILES = [
    "app.py",
    "polling.py",
    "api/index.py",
    "csbot/__init__.py",
    "csbot/config.py",
    "csbot/data_io.py",
    "csbot/engine.py",
    "csbot/errors.py",
    "csbot/keyboards.py",
    "csbot/logging_config.py",
    "csbot/membership.py",
    "csbot/webhook.py",
]

# ---------------------------------------------------------------------------
# Cognitive complexity (SonarSource-style, simplified and documented)
# ---------------------------------------------------------------------------

_NESTING_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.Match)


class _CognitiveVisitor(ast.NodeVisitor):
    """Approximate Sonar cognitive complexity per function.

    Rules implemented:
    - +1 plus current nesting for each if/for/async-for/while/except/match-case.
    - elif/else add +1 without increasing nesting.
    - +1 for each additional boolean operator in a sequence (and/or).
    - +1 for break/continue, +1 for ternary expressions, +1 for recursion.
    - Nested function definitions are measured separately and not counted
      inside the outer function.
    """

    def __init__(self, function_name: str | None = None):
        self.score = 0
        self.nesting = 0
        self.function_name = function_name

    def _visit_nested_block(self, body, *, increase: bool = True):
        if increase:
            self.nesting += 1
        for stmt in body:
            self.visit(stmt)
        if increase:
            self.nesting -= 1

    def visit_FunctionDef(self, node):  # noqa: N802
        if node.name == self.function_name:
            self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_If(self, node):  # noqa: N802
        self._handle_if(node, is_elif=False)

    def _handle_if(self, node: ast.If, *, is_elif: bool):
        # condition expressions
        self.visit(node.test)
        if is_elif:
            self.score += 1
            self._visit_nested_block(node.body, increase=False)
        else:
            self.score += 1 + self.nesting
            self._visit_nested_block(node.body, increase=True)

        orelse = node.orelse
        if len(orelse) == 1 and isinstance(orelse[0], ast.If):
            self._handle_if(orelse[0], is_elif=True)
        elif orelse:
            self.score += 1
            self._visit_nested_block(orelse, increase=True)

    def visit_For(self, node):  # noqa: N802
        self.visit(node.iter)
        self.score += 1 + self.nesting
        self._visit_nested_block(node.body)
        if node.orelse:
            self.score += 1
            self._visit_nested_block(node.orelse)

    visit_AsyncFor = visit_For

    def visit_While(self, node):  # noqa: N802
        self.visit(node.test)
        self.score += 1 + self.nesting
        self._visit_nested_block(node.body)
        if node.orelse:
            self.score += 1
            self._visit_nested_block(node.orelse)

    def visit_ExceptHandler(self, node):  # noqa: N802
        if node.type is not None:
            self.visit(node.type)
        self.score += 1 + self.nesting
        self._visit_nested_block(node.body)

    def visit_Match(self, node):  # noqa: N802
        self.visit(node.subject)
        for case in node.cases:
            self.score += 1 + self.nesting
            self._visit_nested_block(case.body)

    def visit_BoolOp(self, node):  # noqa: N802
        self.score += max(0, len(node.values) - 1)
        self.generic_visit(node)

    def visit_IfExp(self, node):  # noqa: N802
        self.score += 1
        self.generic_visit(node)

    def visit_Break(self, node):  # noqa: N802
        self.score += 1

    def visit_Continue(self, node):  # noqa: N802
        self.score += 1

    def visit_Call(self, node):  # noqa: N802
        if (
            self.function_name
            and isinstance(node.func, ast.Name)
            and node.func.id == self.function_name
        ):
            self.score += 1
        self.generic_visit(node)


def cognitive_complexity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    visitor = _CognitiveVisitor(node.name)
    for stmt in node.body:
        visitor.visit(stmt)
    return visitor.score


# ---------------------------------------------------------------------------
# Token-based structural duplication
# ---------------------------------------------------------------------------

_PLACEHOLDER = {
    tokenize.NAME: "N",
    tokenize.NUMBER: "0",
    tokenize.STRING: "S",
}


def _normalized_tokens(source_segment: str) -> tuple[str, ...]:
    tokens: list[str] = []
    try:
        stream = tokenize.generate_tokens(io.StringIO(source_segment).readline)
        for tok in stream:
            if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER):
                continue
            if tok.type == tokenize.OP:
                tokens.append(tok.string)
            elif tok.type in _PLACEHOLDER:
                tokens.append(_PLACEHOLDER[tok.type])
            else:
                tokens.append(tok.string)
    except (tokenize.TokenError, IndentationError):
        pass
    return tuple(tokens)


@dataclass
class _FuncRecord:
    name: str
    qualname: str
    file: str
    start_line: int
    end_line: int
    sloc: int
    tokens: tuple[str, ...]
    lines: list[str] = field(default_factory=list)


def _count_code_lines(lines: list[str]) -> int:
    count = 0
    in_docstring = False
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(('"""', "'''")):
            quote = stripped[:3]
            # single-line docstrings or the beginning/end of multi-line strings
            if stripped.count(quote) >= 2 and len(stripped) > 3:
                continue
            in_docstring = not in_docstring
            continue
        if in_docstring:
            if '"""' in stripped or "'''" in stripped:
                in_docstring = False
            continue
        count += 1
    return count


def _collect_functions(rel_path: str) -> list[_FuncRecord]:
    abs_path = PROJECT_ROOT / rel_path
    source = abs_path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)
    records: list[_FuncRecord] = []

    def visit(node: ast.AST, prefix: str = ""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{prefix}{child.name}"
                start = child.lineno
                end = getattr(child, "end_lineno", start) or start
                segment_lines = lines[start - 1 : end]
                segment_source = "\n".join(segment_lines)
                sloc = _count_code_lines(segment_lines)
                tokens = _normalized_tokens(segment_source)
                records.append(
                    _FuncRecord(
                        name=child.name,
                        qualname=qual,
                        file=rel_path,
                        start_line=start,
                        end_line=end,
                        sloc=sloc,
                        tokens=tokens,
                        lines=segment_lines,
                    )
                )
                # nested functions get their own record but outer keeps lines too
                visit(child, prefix=f"{qual}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, prefix=f"{child.name}.")
            else:
                visit(child, prefix=prefix)

    visit(tree)
    return records


def _duplication(functions: list[_FuncRecord]) -> dict:
    groups: dict[tuple[str, ...], list[_FuncRecord]] = defaultdict(list)
    for fn in functions:
        if len(fn.tokens) >= 12:
            groups[fn.tokens].append(fn)
    duplicate_groups = [g for g in groups.values() if len(g) > 1]
    duplicate_groups.sort(key=lambda g: (-len(g), -g[0].sloc, g[0].name))
    duplicated_sloc = sum(fn.sloc for group in duplicate_groups for fn in group)
    total_sloc = sum(fn.sloc for fn in functions)
    examples = []
    for group in duplicate_groups[:8]:
        first = group[0]
        examples.append(
            {
                "count": len(group),
                "sloc_per_copy": first.sloc,
                "names": [f"{f.file}:{f.qualname}" for f in group[:6]],
                "sample": first.qualname,
            }
        )
    return {
        "duplicate_function_groups": len(duplicate_groups),
        "functions_in_duplicate_groups": sum(len(g) for g in duplicate_groups),
        "duplicated_sloc": duplicated_sloc,
        "function_sloc_total": total_sloc,
        "duplicated_sloc_percent": (duplicated_sloc / total_sloc * 100.0) if total_sloc else 0.0,
        "examples": examples,
    }


# ---------------------------------------------------------------------------
# Coupling (internal import graph)
# ---------------------------------------------------------------------------

_MODULE_NAMES = {
    "baseline/main.py": "main",
    "baseline/config.py": "config",
    "baseline/global_vars.py": "global_vars",
    "baseline/term1_keyboard.py": "term1_keyboard",
    "baseline/term2_keyboard.py": "term2_keyboard",
    "app.py": "app",
    "polling.py": "polling",
    "api/index.py": "api.index",
    "csbot/__init__.py": "csbot",
    "csbot/config.py": "csbot.config",
    "csbot/data_io.py": "csbot.data_io",
    "csbot/engine.py": "csbot.engine",
    "csbot/errors.py": "csbot.errors",
    "csbot/keyboards.py": "csbot.keyboards",
    "csbot/logging_config.py": "csbot.logging_config",
    "csbot/membership.py": "csbot.membership",
    "csbot/webhook.py": "csbot.webhook",
}


def _resolve_internal(module_name: str, imported: str, internal: set[str]) -> str | None:
    if imported in internal:
        return imported
    # `from .config import X` inside csbot.engine resolves to csbot.config
    if module_name.startswith("csbot.") and imported.startswith("csbot."):
        return imported if imported in internal else None
    if imported.startswith("csbot.") and imported in internal:
        return imported
    parts = imported.split(".")
    while parts:
        candidate = ".".join(parts)
        if candidate in internal:
            return candidate
        parts.pop()
    return None


def _coupling(files: list[str]) -> dict:
    module_names = {_MODULE_NAMES[f]: f for f in files}
    internal = set(module_names)
    efferent: dict[str, set[str]] = {m: set() for m in internal}
    afferent: dict[str, set[str]] = {m: set() for m in internal}
    external_imports: Counter[str] = Counter()
    total_import_statements = 0

    for module in internal:
        source = (PROJECT_ROOT / module_names[module]).read_text(encoding="utf-8")
        tree = ast.parse(source)
        package = module.rsplit(".", 1)[0] if "." in module and module != "csbot" else ""

        def handle_import(imported: str, level: int = 0):
            nonlocal total_import_statements
            total_import_statements += 1
            if level > 0:
                base_parts = package.split(".") if package else []
                base = ".".join(base_parts[: len(base_parts) - level + 1])
                target = f"{base}.{imported}".strip(".") if imported else base
                if target in internal:
                    efferent[module].add(target)
                    afferent[target].add(module)
                return
            resolved = _resolve_internal(module, imported, internal)
            if resolved and resolved != module:
                efferent[module].add(resolved)
                afferent[resolved].add(module)
            elif not resolved:
                top = imported.split(".")[0]
                if top not in {"csbot", "config", "global_vars", "term1_keyboard", "term2_keyboard"}:
                    external_imports[top] += 1

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    handle_import(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    handle_import(node.module, level=node.level)
                elif node.level:
                    for alias in node.names:
                        handle_import(alias.name, level=node.level)

    fan_out = {m: len(efferent[m]) for m in internal}
    fan_in = {m: len(afferent[m]) for m in internal}
    instability = {
        m: (fan_out[m] / (fan_out[m] + fan_in[m])) if (fan_out[m] + fan_in[m]) else 0.0
        for m in internal
    }
    edges = sum(fan_out.values())
    return {
        "modules": len(internal),
        "internal_import_edges": edges,
        "total_import_statements": total_import_statements,
        "avg_fan_out": sum(fan_out.values()) / len(internal),
        "avg_fan_in": sum(fan_in.values()) / len(internal),
        "max_fan_in": max(fan_in.values()) if fan_in else 0,
        "max_fan_in_modules": sorted(m for m, v in fan_in.items() if v == max(fan_in.values())) if fan_in else [],
        "avg_instability": sum(instability.values()) / len(internal),
        "external_imports": dict(sorted(external_imports.items())),
        "per_module": {
            m: {"fan_in": fan_in[m], "fan_out": fan_out[m], "instability": round(instability[m], 3)}
            for m in sorted(internal)
        },
    }


# ---------------------------------------------------------------------------
# Per-version aggregation
# ---------------------------------------------------------------------------


def analyze_version(label: str, files: list[str]) -> dict:
    file_metrics = []
    all_functions: list[_FuncRecord] = []
    total = Counter()

    for rel_path in files:
        source = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        raw = analyze(source)
        cc_blocks = cc_visit(source)
        func_cc = [b for b in cc_blocks if b.__class__.__name__ in {"Function", "Method"}]
        functions = _collect_functions(rel_path)
        all_functions.extend(functions)

        cog_by_line = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cog_by_line[node.lineno] = cognitive_complexity(node)
        cogs = list(cog_by_line.values())

        for key in ("loc", "lloc", "sloc", "comments", "multi", "blank", "single_comments"):
            total[key] += getattr(raw, key)

        file_metrics.append(
            {
                "file": rel_path,
                "loc": raw.loc,
                "sloc": raw.sloc,
                "lloc": raw.lloc,
                "comments": raw.comments + raw.single_comments,
                "blanks": raw.blank,
                "functions": len(functions),
                "avg_cc": (sum(b.complexity for b in func_cc) / len(func_cc)) if func_cc else 0.0,
                "max_cc": max((b.complexity for b in func_cc), default=0),
                "cognitive_total": sum(cogs),
                "cognitive_max": max(cogs, default=0),
                "maintainability_index": round(mi_visit(source, True), 2),
                "mi_rank": mi_rank(mi_visit(source, True)),
            }
        )

    cc_values = []
    for rel_path in files:
        source = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
        for block in cc_visit(source):
            if block.__class__.__name__ in {"Function", "Method"}:
                cc_values.append((block.complexity, f"{rel_path}:{block.name}"))

    cogs = []
    for rel_path in files:
        tree = ast.parse((PROJECT_ROOT / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cogs.append((cognitive_complexity(node), f"{rel_path}:{node.name}"))

    mi_values = [(row["maintainability_index"], row["sloc"], row["file"]) for row in file_metrics]
    mi_weighted = (
        sum(mi * max(sloc, 1) for mi, sloc, _ in mi_values) / sum(max(sloc, 1) for _, sloc, _ in mi_values)
        if mi_values
        else 0.0
    )
    total_cc = sum(v for v, _ in cc_values)
    max_cc = max(cc_values, default=(0, ""))
    total_cog = sum(v for v, _ in cogs)
    max_cog = max(cogs, default=(0, ""))

    return {
        "label": label,
        "files": files,
        "totals": {
            "files": len(files),
            "loc": total["loc"],
            "sloc": total["sloc"],
            "lloc": total["lloc"],
            "comments": total["comments"],
            "blanks": total["blank"],
            "functions": len(all_functions),
            "top_level_or_nested_functions": len(all_functions),
            "cyclomatic_total": total_cc,
            "cyclomatic_avg": (total_cc / len(cc_values)) if cc_values else 0.0,
            "cyclomatic_max": max_cc[0],
            "cyclomatic_max_at": max_cc[1],
            "cognitive_total": total_cog,
            "cognitive_avg": (total_cog / len(cogs)) if cogs else 0.0,
            "cognitive_max": max_cog[0],
            "cognitive_max_at": max_cog[1],
            "maintainability_index_avg": sum(v for v, _, _ in mi_values) / len(mi_values) if mi_values else 0.0,
            "maintainability_index_weighted": mi_weighted,
            "maintainability_rank": mi_rank(mi_weighted),
        },
        "duplication": _duplication(all_functions),
        "coupling": _coupling(files),
        "per_file": file_metrics,
    }


def runtime_dependencies() -> dict:
    def read_reqs(path: Path) -> list[str]:
        names = []
        if not path.exists():
            return names
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("-"):
                continue
            names.append(re.split(r"[=<>!~\\[]", line, maxsplit=1)[0].strip())
        return names

    runtime = read_reqs(PROJECT_ROOT / "requirements.txt")
    dev_all = read_reqs(PROJECT_ROOT / "requirements-dev.txt")
    dev = [d for d in dev_all if d not in runtime]
    return {
        "runtime_count": len(runtime),
        "runtime": runtime,
        "dev_count": len(dev),
        "dev": dev,
        "baseline_runtime_count": 1,
        "baseline_runtime": ["pyTelegramBotAPI==4.21.0 (from git commit d9debf3)"],
    }


def read_coverage() -> dict | None:
    path = REPORTS_DIR / "coverage.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    totals = data.get("totals", {})
    return {
        "percent_covered": totals.get("percent_covered"),
        "covered_lines": totals.get("covered_lines"),
        "num_statements": totals.get("num_statements"),
        "missing_lines": totals.get("missing_lines"),
        "excluded_lines": totals.get("excluded_lines"),
        "report": "reports/coverage.json (pytest-cov)",
    }


def fmt(value, digits=2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def build_markdown(results: dict) -> str:
    b = results["baseline"]
    n = results["new"]
    bt, nt = b["totals"], n["totals"]
    lines = [
        "# Software Metrics Report — Baseline vs Refactored",
        "",
        f"Generated: {results['generated_at']}",
        "",
        "Tools: `radon 6.0.1` (raw, cyclomatic complexity, maintainability index), Python `ast`/`tokenize` scripts in `scripts/metrics.py` (function count, Sonar-style cognitive complexity, structural duplication, coupling), `pytest-cov` (coverage).",
        "",
        "Scope: production Python code only. Baseline = the 4 parseable original modules under `baseline/` (`main.py`, `global_vars.py`, `term1_keyboard.py`, `term2_keyboard.py`); `baseline/config.py` is invalid Python (blank channel assignments) and is excluded from AST/radon analysis. Refactored = `app.py`, `polling.py`, `api/index.py`, and `csbot/*.py`. Tests and benchmark scripts are not counted as production code.",
        "",
        "## Summary",
        "",
        "| Metric | Baseline | Refactored | Change |",
        "|---|---:|---:|---:|",
        f"| Files | {bt['files']} | {nt['files']} | {nt['files'] - bt['files']:+d} |",
        f"| LOC (total lines) | {bt['loc']} | {nt['loc']} | {nt['loc'] - bt['loc']:+d} |",
        f"| SLOC (source lines of code) | {bt['sloc']} | {nt['sloc']} | {nt['sloc'] - bt['sloc']:+d} |",
        f"| LLOC (logical lines) | {bt['lloc']} | {nt['lloc']} | {nt['lloc'] - bt['lloc']:+d} |",
        f"| Functions | {bt['functions']} | {nt['functions']} | {nt['functions'] - bt['functions']:+d} |",
        f"| Cyclomatic complexity total | {bt['cyclomatic_total']} | {nt['cyclomatic_total']} | {nt['cyclomatic_total'] - bt['cyclomatic_total']:+d} |",
        f"| Cyclomatic complexity avg / function | {fmt(bt['cyclomatic_avg'])} | {fmt(nt['cyclomatic_avg'])} | {nt['cyclomatic_avg'] - bt['cyclomatic_avg']:+.2f} |",
        f"| Cyclomatic complexity max | {bt['cyclomatic_max']} ({bt['cyclomatic_max_at']}) | {nt['cyclomatic_max']} ({nt['cyclomatic_max_at']}) | |",
        f"| Cognitive complexity total | {bt['cognitive_total']} | {nt['cognitive_total']} | {nt['cognitive_total'] - bt['cognitive_total']:+d} |",
        f"| Cognitive complexity avg / function | {fmt(bt['cognitive_avg'])} | {fmt(nt['cognitive_avg'])} | {nt['cognitive_avg'] - bt['cognitive_avg']:+.2f} |",
        f"| Cognitive complexity max | {bt['cognitive_max']} ({bt['cognitive_max_at']}) | {nt['cognitive_max']} ({nt['cognitive_max_at']}) | |",
        f"| Duplicate function groups | {b['duplication']['duplicate_function_groups']} | {n['duplication']['duplicate_function_groups']} | {n['duplication']['duplicate_function_groups'] - b['duplication']['duplicate_function_groups']:+d} |",
        f"| Functions in duplicate groups | {b['duplication']['functions_in_duplicate_groups']} | {n['duplication']['functions_in_duplicate_groups']} | {n['duplication']['functions_in_duplicate_groups'] - b['duplication']['functions_in_duplicate_groups']:+d} |",
        f"| Duplicated SLOC | {b['duplication']['duplicated_sloc']} ({fmt(b['duplication']['duplicated_sloc_percent'])}%) | {n['duplication']['duplicated_sloc']} ({fmt(n['duplication']['duplicated_sloc_percent'])}%) | |",
        f"| Internal import edges (coupling) | {b['coupling']['internal_import_edges']} | {n['coupling']['internal_import_edges']} | {n['coupling']['internal_import_edges'] - b['coupling']['internal_import_edges']:+d} |",
        f"| Avg fan-out (internal modules imported per module) | {fmt(b['coupling']['avg_fan_out'])} | {fmt(n['coupling']['avg_fan_out'])} | {n['coupling']['avg_fan_out'] - b['coupling']['avg_fan_out']:+.2f} |",
        f"| Avg fan-in | {fmt(b['coupling']['avg_fan_in'])} | {fmt(n['coupling']['avg_fan_in'])} | {n['coupling']['avg_fan_in'] - b['coupling']['avg_fan_in']:+.2f} |",
        f"| Max fan-in | {b['coupling']['max_fan_in']} ({', '.join(b['coupling']['max_fan_in_modules'])}) | {n['coupling']['max_fan_in']} ({', '.join(n['coupling']['max_fan_in_modules'])}) | |",
        f"| Avg instability | {fmt(b['coupling']['avg_instability'])} | {fmt(n['coupling']['avg_instability'])} | {n['coupling']['avg_instability'] - b['coupling']['avg_instability']:+.2f} |",
        f"| Maintainability Index (SLOC-weighted avg, 0–100) | {fmt(bt['maintainability_index_weighted'])} ({bt['maintainability_rank']}) | {fmt(nt['maintainability_index_weighted'])} ({nt['maintainability_rank']}) | {nt['maintainability_index_weighted'] - bt['maintainability_index_weighted']:+.2f} |",
        f"| Runtime dependencies | {results['dependencies']['baseline_runtime_count']} | {results['dependencies']['runtime_count']} | {results['dependencies']['runtime_count'] - results['dependencies']['baseline_runtime_count']:+d} |",
        f"| Dev dependencies (not deployed) | n/a | {results['dependencies']['dev_count']} | |",
        f"| Test coverage (line, `csbot` package) | not available (no tests existed) | {fmt((results.get('coverage') or {}).get('percent_covered'))}% | |",
        "",
        "## Notes on definitions and honesty",
        "",
        "- **Baseline data**: baseline files are exact copies from commit `d9debf3`. `baseline/config.py` is excluded from static metrics because it is invalid Python (blank channel assignments), and the baseline could not run without the stubbed config used in `scripts/benchmark.py`.",
        "- **Function count**: AST `FunctionDef`/`AsyncFunctionDef` including nested functions. The baseline has 65 functions, 22 of them named `redirect`; the refactored engine replaces them with one table-driven handler.",
        "- **Cyclomatic complexity**: radon average/max over function and method blocks. Baseline inline lambdas and nested closures are not counted as separate blocks by radon, same as refactored code.",
        "- **Cognitive complexity**: SonarSource-style approximation computed by `scripts/metrics.py` (`if/for/while/except/match` nesting, `elif/else`, boolean sequences, ternary, recursion, `break/continue`). It is not a Sonar binary; absolute values are estimates from the documented rules, comparisons are like-for-like using the same visitor.",
        "- **Duplication**: functions with identical normalized token streams (identifiers → `N`, numbers → `0`, strings → `S`, length ≥ 12 tokens). This detects structural clones such as the 22 baseline `redirect` functions, which differ only in the keyboard builder they call. Duplicated SLOC counts all copies in duplicate groups as a share of total function SLOC.",
        "- **Coupling**: internal import graph across production modules (fan-in = modules importing a module, fan-out = internal modules a module imports, instability = Ce/(Ca+Ce)). External library imports are listed in `reports/metrics.json`.",
        "- **Maintainability Index**: radon `mi_visit(code, True)` per file; weighted average uses SLOC weights. Scale: A ≥ 20 (high), B 10–19 (medium), C < 10 (low).",
        "- **Dependency count**: runtime packages in `requirements.txt` (baseline: 1, `pyTelegramBotAPI==4.21.0`); dev tools (`pytest`, `pytest-cov`, `radon`) are in `requirements-dev.txt` and are not deployed.",
        f"- **Test coverage**: line coverage of `csbot/` from `pytest --cov=csbot` (see `reports/coverage.json`); the webhook/Werkzeug framework packages are not counted.",
        "",
        "## Per-file details",
        "",
        "### Baseline",
        "",
        "| File | LOC | SLOC | Functions | Avg CC | Max CC | Cognitive total | MI | Rank |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in b["per_file"]:
        lines.append(
            f"| `{row['file']}` | {row['loc']} | {row['sloc']} | {row['functions']} | {fmt(row['avg_cc'])} | {row['max_cc']} | {row['cognitive_total']} | {fmt(row['maintainability_index'])} | {row['mi_rank']} |"
        )
    lines += [
        "",
        "### Refactored",
        "",
        "| File | LOC | SLOC | Functions | Avg CC | Max CC | Cognitive total | MI | Rank |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in n["per_file"]:
        lines.append(
            f"| `{row['file']}` | {row['loc']} | {row['sloc']} | {row['functions']} | {fmt(row['avg_cc'])} | {row['max_cc']} | {row['cognitive_total']} | {fmt(row['maintainability_index'])} | {row['mi_rank']} |"
        )

    lines += [
        "",
        "## Duplication details",
        "",
        f"- Baseline: {b['duplication']['duplicate_function_groups']} duplicate groups, {b['duplication']['functions_in_duplicate_groups']} functions, {b['duplication']['duplicated_sloc']}/{b['duplication']['function_sloc_total']} function SLOC ({fmt(b['duplication']['duplicated_sloc_percent'])}%).",
        f"- Refactored: {n['duplication']['duplicate_function_groups']} duplicate groups, {n['duplication']['functions_in_duplicate_groups']} functions, {n['duplication']['duplicated_sloc']}/{n['duplication']['function_sloc_total']} function SLOC ({fmt(n['duplication']['duplicated_sloc_percent'])}%).",
        "",
    ]
    for label, data in (("Baseline", b), ("Refactored", n)):
        if data["duplication"]["examples"]:
            lines.append(f"**{label} duplicate groups (up to 8 shown):**")
            for ex in data["duplication"]["examples"]:
                lines.append(
                    f"- {ex['count']} copies × ~{ex['sloc_per_copy']} SLOC — e.g. {', '.join(ex['names'][:3])}"
                )
            lines.append("")

    lines += [
        "## Coupling details (refactored)",
        "",
        "| Module | Fan-in | Fan-out | Instability |",
        "|---|---:|---:|---:|",
    ]
    for module, row in n["coupling"]["per_module"].items():
        lines.append(
            f"| `{module}` | {row['fan_in']} | {row['fan_out']} | {row['instability']} |"
        )
    lines += [
        "",
        "## Dependencies",
        "",
        f"- Runtime ({results['dependencies']['runtime_count']}): {', '.join(results['dependencies']['runtime']) or 'none'}",
        f"- Baseline runtime ({results['dependencies']['baseline_runtime_count']}): {', '.join(results['dependencies']['baseline_runtime'])}",
        f"- Dev only ({results['dependencies']['dev_count']}): {', '.join(results['dependencies']['dev']) or 'none'}",
        "",
        "Raw numbers and per-module coupling: `reports/metrics.json`.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    baseline = analyze_version("baseline", BASELINE_FILES)
    new = analyze_version("new", NEW_FILES)
    results = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline": baseline,
        "new": new,
        "dependencies": runtime_dependencies(),
        "coverage": read_coverage(),
    }
    REPORTS_DIR.mkdir(exist_ok=True)
    json_path = REPORTS_DIR / "metrics.json"
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path = REPORTS_DIR / "METRICS.md"
    md_path.write_text(build_markdown(results), encoding="utf-8")
    print(f"Wrote {json_path} and {md_path}")
    print(f"baseline: LOC={baseline['totals']['loc']} SLOC={baseline['totals']['sloc']} functions={baseline['totals']['functions']} CCavg={baseline['totals']['cyclomatic_avg']:.2f} MI={baseline['totals']['maintainability_index_weighted']:.2f}")
    print(f"new:      LOC={new['totals']['loc']} SLOC={new['totals']['sloc']} functions={new['totals']['functions']} CCavg={new['totals']['cyclomatic_avg']:.2f} MI={new['totals']['maintainability_index_weighted']:.2f}")
    print(f"duplication groups: baseline={baseline['duplication']['duplicate_function_groups']} new={new['duplication']['duplicate_function_groups']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
