from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from csbot.data_io import (
    ContentStore,
    DataIntegrityError,
    channel_for_command,
    channel_key_for_command,
    load_catalog,
    load_content,
    load_json_strict,
    validate_mappings,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
BASELINE_DIR = Path(__file__).resolve().parent.parent / "baseline"


def test_original_mappings_preserved_except_separator():
    for filename in ("terms_btn2cmd.json", "terms_cmd2values.json"):
        current = json.loads((DATA_DIR / filename).read_text(encoding="utf-8"))
        baseline = json.loads((BASELINE_DIR / filename).read_text(encoding="utf-8"))

        def clean(obj):
            if "commands" in obj:
                return {
                    "commands": {
                        k: v for k, v in obj["commands"].items() if not k.startswith("---")
                    }
                }
            return {k: v for k, v in obj.items() if not k.startswith("---")}

        assert clean(current) == clean(baseline), filename


def test_mapping_counts_and_stats():
    catalog = load_catalog(DATA_DIR)
    content = load_content(DATA_DIR)
    report = validate_mappings(catalog, content)
    assert report.ok, report.errors
    assert report.stats == {
        "buttons_mapped": 124,
        "commands_total": 126,
        "commands_with_content": 104,
        "commands_null": 22,
        "unlinked_commands": 2,
        "orphan_button_mappings": 3,
    }
    assert len(report.warnings) == 5
    assert content.posts_for("algo_lab_old") == (44,)
    assert content.posts_for("webprogramming_full") == (86,)
    assert content.channel_key_for("webprogramming_full") == "cs_stg4_deleted"
    assert content.posts_for("algo_theo_full") == (84,)
    assert content.channel_key_for("algo_theo_full") == "cs_stg4_deleted"
    assert content.posts_for("operation_systems_theo_qa_lectures") is None
    assert content.posts_for("missing_command") is None
    assert content.command_for_button("📈 مادة السنة السابقة 🕐") == "algo_lab_old"


def test_strict_json_rejects_duplicate_keys(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"a": 1, "a": 2}', encoding="utf-8")
    with pytest.raises(DataIntegrityError, match="Duplicate key"):
        load_json_strict(path)


@pytest.mark.parametrize(
    "command,expected",
    [
        ("webprogramming_full", "cs_stg4"),
        ("webprogramming_lectures", "cs_stg4_onefile"),
        ("algo_theo_ar_all_lectures", "cs_stg4_onefile"),
        ("webprogramming_summarize_lectures", "cs_stg4_onefile"),
        ("webprogramming_qa_lectures", "cs_stg4_onefile"),
        ("webprogramming_adds_lectures", "cs_stg4_onefile"),
        ("algo_lab_old", "cs_stg4_deleted"),
        ("webprogramming_app", "cs_apps"),
        ("x_full_lectures", "cs_stg4"),  # original precedence: _full checked first
        ("unknown_command", None),
    ],
)
def test_channel_suffix_rules_preserved(command, expected):
    assert channel_key_for_command(command) == expected


def test_channel_id_resolution():
    ids = {
        "cs_stg4": 1,
        "cs_stg4_onefile": 2,
        "cs_stg4_deleted": 3,
        "cs_apps": 4,
    }
    assert channel_for_command("algo_lab_old", ids) == 3
    assert channel_for_command("algo_theo_ar_lectures", ids) == 2
    assert channel_for_command("unknown", ids) is None
    assert channel_for_command("webprogramming_full", ids, "cs_stg4_deleted") == 3


def test_validation_reports_missing_command_and_bad_button():
    catalog = load_catalog(DATA_DIR)
    content = load_content(DATA_DIR)
    broken = ContentStore(
        {**content.button_to_command, "زر جديد": "missing_command"},
        dict(content.command_to_posts),
    )
    report = validate_mappings(catalog, broken)
    assert not report.ok
    assert any("Content button not shown" in w for w in report.warnings)
    assert any("Button command missing" in e for e in report.errors)

    missing_route = ContentStore(
        {k: v for k, v in content.button_to_command.items() if k != "📈 مادة السنة السابقة 🕐"},
        dict(content.command_to_posts),
    )
    report2 = validate_mappings(catalog, missing_route)
    assert not report2.ok
    assert any("Displayed button has no route" in e for e in report2.errors)


def test_data_rejects_empty_button_command():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "terms_btn2cmd.json").write_text('{"زر": ""}', encoding="utf-8")
        (tmp_path / "terms_cmd2values.json").write_text(
            json.dumps({"commands": {"x": None}}), encoding="utf-8"
        )
        with pytest.raises(DataIntegrityError):
            load_content(tmp_path)


def _load_baseline_module(name: str, filename: str, search_path: str):
    spec = importlib.util.spec_from_file_location(name, BASELINE_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    old_path = list(sys.path)
    sys.path.insert(0, search_path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = old_path
    return module


def _rows(markup):
    return [
        [(b["text"] if isinstance(b, dict) else b.text) for b in row]
        for row in markup.keyboard
    ]


def test_catalog_keyboards_match_baseline_exactly():
    saved_global_vars = sys.modules.get("global_vars")
    try:
        baseline_gv = _load_baseline_module(
            "global_vars", "global_vars.py", str(BASELINE_DIR)
        )
        baseline_t1 = _load_baseline_module(
            "term1_keyboard", "term1_keyboard.py", str(BASELINE_DIR)
        )
        baseline_t2 = _load_baseline_module(
            "term2_keyboard", "term2_keyboard.py", str(BASELINE_DIR)
        )
    finally:
        if saved_global_vars is not None:
            sys.modules["global_vars"] = saved_global_vars
        else:
            sys.modules.pop("global_vars", None)

    catalog = load_catalog(DATA_DIR)
    assert catalog["courses"]["term1"]["main_menu"] == _rows(
        baseline_t1.main_term1_keyboard()
    )
    assert catalog["courses"]["term2"]["main_menu"] == _rows(
        baseline_t2.main_term2_keyboard()
    )

    term1_subjects = {
        baseline_gv.web_prog_title: baseline_t1.web_prog_buttons,
        baseline_gv.algo_lab_title: baseline_t1.algo_lab_buttons,
        baseline_gv.algo_theo_title: baseline_t1.algo_theo_buttons,
        baseline_gv.computer_security_lab_title: baseline_t1.computer_security_lab_buttons,
        baseline_gv.computer_security_theo_title: baseline_t1.computer_security_theo_buttons,
        baseline_gv.operation_systems_lab_title: baseline_t1.operation_systems_lab_buttons,
        baseline_gv.operation_systems_theo_title: baseline_t1.operation_systems_theo_buttons,
        baseline_gv.image_process_lab_title: baseline_t1.image_process_lab_buttons,
        baseline_gv.image_process_theo_title: baseline_t1.image_process_theo_buttons,
        baseline_gv.dis_systems_lab_title: baseline_t1.dis_systems_lab_buttons,
        baseline_gv.dis_systems_theo_title: baseline_t1.dis_systems_theo_buttons,
    }
    term2_subjects = {
        baseline_gv.english_title: baseline_t2.english_buttons,
        baseline_gv.cloud_computing_lab_title: baseline_t2.cloud_computing_lab_buttons,
        baseline_gv.cloud_computing_theo_title: baseline_t2.cloud_computing_theo_buttons,
        baseline_gv.mobile_applications_lab_title: baseline_t2.mobile_applications_lab_buttons,
        baseline_gv.mobile_applications_theo_title: baseline_t2.mobile_applications_theo_buttons,
        baseline_gv.iot_lab_title: baseline_t2.iot_lab_buttons,
        baseline_gv.iot_theo_title: baseline_t2.iot_theo_buttons,
        baseline_gv.design_and_analyze_systems_lab_title: baseline_t2.design_and_analyze_systems_lab_buttons,
        baseline_gv.design_and_analyze_systems_theo_title: baseline_t2.design_and_analyze_systems_theo_buttons,
    }
    for course_name, expected in (("term1", term1_subjects), ("term2", term2_subjects)):
        actual = {
            subject["title"]: subject["keyboard"]
            for subject in catalog["courses"][course_name]["subjects"]
        }
        assert set(actual) == set(expected)
        for title, builder in expected.items():
            assert actual[title] == _rows(builder()), title

    # Rating keyboard layout matches the baseline builder exactly.
    catalog_rating_rows = [
        [text] for text in catalog["rating"]["options"]
    ] + [[catalog["rating"]["exit_button"]]]
    assert catalog_rating_rows == _rows(baseline_t2.give_rating())
