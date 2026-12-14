"""Unit tests for stripping control characters from model output (PZB-1243).

Built up one test at a time, ordered by the transformation priority premise.
"""

from src.shared.text_sanitize import (
    strip_control_chars,
    strip_control_chars_deep,
)
from tests.conftest import logged


def test_accented_text_passes_through_unchanged():
    assert strip_control_chars("Paraná", field="insight_text") == "Paraná"


def test_nul_is_removed():
    assert strip_control_chars("Piau\x00", field="insight_text") == "Piau"


def test_other_control_characters_are_removed():
    assert (
        strip_control_chars("Maranh\x03o", field="insight_text") == "Maranho"
    )


def test_tab_newline_and_carriage_return_survive():
    assert (
        strip_control_chars("a\tb\nc\r\n", field="insight_text")
        == "a\tb\nc\r\n"
    )


def test_del_is_removed():
    assert strip_control_chars("Guam\x7f", field="insight_text") == "Guam"


def test_replacement_character_is_removed():
    assert strip_control_chars("Guam�", field="insight_text") == "Guam"


def test_stripping_logs_one_warning_with_field_and_count(captured_logs):
    strip_control_chars("Piau\x00 and Maranh\x03o", field="insight_text")

    (fields,) = logged(captured_logs, "warning")
    assert fields["event"] == "control_chars_stripped"
    assert fields["field"] == "insight_text"
    assert fields["count"] == 2


def test_warning_lists_removed_codepoints(captured_logs):
    strip_control_chars("Piau\x00 and Maranh\x03o", field="insight_text")

    (fields,) = logged(captured_logs, "warning")
    assert fields["codepoints"] == ["U+0000", "U+0003"]


def test_repeated_codepoint_is_listed_once_but_counted_each_time(
    captured_logs,
):
    strip_control_chars("Piau\x00 and Piau\x00", field="insight_text")

    (fields,) = logged(captured_logs, "warning")
    assert fields["codepoints"] == ["U+0000"]
    assert fields["count"] == 2


def test_snippet_shows_removed_characters_escaped(captured_logs):
    strip_control_chars("Paraná and Maranh\x03o", field="insight_text")

    (fields,) = logged(captured_logs, "warning")
    assert fields["snippet"] == "Paraná and Maranh\\x03o"


def test_snippet_is_a_window_around_the_first_removed_character(captured_logs):
    strip_control_chars("a" * 30 + "\x00" + "b" * 30, field="insight_text")

    (fields,) = logged(captured_logs, "warning")
    assert fields["snippet"] == "a" * 20 + "\\x00" + "b" * 20


def test_clean_text_logs_nothing(captured_logs):
    strip_control_chars("Paraná\tMaranhão\n", field="insight_text")

    assert logged(captured_logs, "warning") == []


def test_deep_cleans_a_plain_string():
    assert strip_control_chars_deep("Piau\x00", field="chart_row:create") == (
        "Piau"
    )


def test_deep_leaves_numbers_and_none_unchanged():
    assert strip_control_chars_deep(5, field="chart_row:create") == 5
    assert strip_control_chars_deep(None, field="chart_row:create") is None


def test_deep_cleans_dict_values():
    row = {"state": "Piau\x00", "loss": 5}

    assert strip_control_chars_deep(row, field="chart_row:create") == {
        "state": "Piau",
        "loss": 5,
    }


def test_deep_cleans_dict_keys():
    row = {"lo\x00ss": 5, "região": "Nordeste"}

    assert strip_control_chars_deep(row, field="chart_row:create") == {
        "loss": 5,
        "região": "Nordeste",
    }


def test_deep_cleans_every_row_in_a_list():
    rows = [{"state": "Piau\x00"}, {"state": "Paraná"}, {"state": "Guam\x7f"}]

    assert strip_control_chars_deep(rows, field="chart_row:create") == [
        {"state": "Piau"},
        {"state": "Paraná"},
        {"state": "Guam"},
    ]


def test_deep_cleans_nested_dicts_and_lists():
    row = {"meta": {"regions": ["Nordest\x00e", {"name": "Norte\x03"}]}}

    assert strip_control_chars_deep(row, field="chart_row:create") == {
        "meta": {"regions": ["Nordeste", {"name": "Norte"}]}
    }


def test_deep_warnings_carry_the_given_field(captured_logs):
    strip_control_chars_deep(
        [{"state": "Piau\x00"}, {"lo\x00ss": 5}], field="chart_row:create"
    )

    assert [
        fields["field"] for fields in logged(captured_logs, "warning")
    ] == [
        "chart_row:create",
        "chart_row:create",
    ]
