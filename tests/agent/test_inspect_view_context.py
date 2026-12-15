"""Tests for the inspect_view_context agent tool and the view breadcrumb."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest

from src.agent.middleware import format_session_block
from src.agent.tools.inspect_view_context import (
    TEXT_WIDGET_CHAR_LIMIT,
    _chart_variables,
    _extract_insight_ids,
    _format_alerts_widget,
    _format_map_widget,
    _format_text_widget,
    format_chart_data,
    format_dashboard,
    format_insights,
    format_numeric_stats,
    format_view_context,
    inspect_view_context,
)

VIEW_STATE = {
    "view_context": {
        "page": "sandbox",
        "viewport": {"bbox": [-74, -34, -34, 5], "zoom": 5},
        "visible_layers": [
            {"id": "tree-cover", "name": "Tree cover"},
            {"id": "fire-alerts", "name": "Fire alerts"},
        ],
        "visible_aois": [
            {"source": "gadm", "src_id": "BRA.24_1", "name": "São Paulo"}
        ],
        "selected_basemap": "satellite",
    }
}


def _content(command):
    return command.update["messages"][0].content


def _fake_insight(**kwargs):
    """Build an object shaped like InsightOrm (+ charts) for formatting tests."""
    defaults = dict(
        id=uuid4(),
        insight_text="Tree cover loss rose 12% over the period.",
        follow_up_suggestions=["Compare to fires", "Break down by driver"],
        is_public=False,
        user_id="user-1",
        created_at=datetime(2026, 6, 1),
        charts=[
            SimpleNamespace(
                title="Annual tree cover loss",
                chart_type="bar",
                x_axis="year",
                y_axis="loss_ha",
                color_field="",
                stack_field="",
                group_field="",
                series_fields=[],
                chart_data=[{"year": 2020}, {"year": 2021}],
            )
        ],
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


@pytest.mark.asyncio
async def test_inspect_view_context_returns_snapshot():
    command = await inspect_view_context.coroutine(
        state=VIEW_STATE, tool_call_id="t1"
    )
    content = _content(command)
    assert "Page: sandbox" in content
    assert "Tree cover" in content
    assert "Fire alerts" in content
    assert "São Paulo" in content
    # Unknown keys are surfaced, not dropped.
    assert "selected_basemap" in content


@pytest.mark.asyncio
async def test_inspect_view_context_handles_missing_state():
    command = await inspect_view_context.coroutine(state={}, tool_call_id="t1")
    assert "No frontend view context" in _content(command)


def test_format_view_context_empty():
    assert "No frontend view context" in format_view_context({})


def test_breadcrumb_present_with_view_context():
    block = format_session_block(VIEW_STATE)
    assert "View: sandbox page · 2 layer(s) · 1 AOI(s) visible" in block
    assert "call inspect_view_context for details" in block
    # The bulky detail (exact viewport, layer ids) stays out of the prompt.
    assert "BRA.24_1" not in block


def test_breadcrumb_none_without_view_context():
    assert "View: none" in format_session_block({})


def test_breadcrumb_includes_insight_count():
    state = {"view_context": {"page": "sandbox", "visible_insights": [{}, {}]}}
    assert "2 insight(s) on screen" in format_session_block(state)


def test_extract_insight_ids_parses_dicts_strings_and_skips_bad():
    good = uuid4()
    refs = [{"id": str(good)}, str(uuid4()), {"id": None}, "not-a-uuid"]
    ids = _extract_insight_ids(refs)
    assert good in ids
    assert all(isinstance(i, UUID) for i in ids)
    assert len(ids) == 2  # the None and the bad string are skipped


def test_chart_variables_lists_only_populated_fields():
    chart = SimpleNamespace(
        x_axis="year",
        y_axis="loss_ha",
        color_field="driver",
        stack_field="",
        group_field="",
        series_fields=[],
    )
    out = _chart_variables(chart)
    assert "x=year" in out and "y=loss_ha" in out and "color=driver" in out
    assert "stack=" not in out


@pytest.mark.asyncio
async def test_format_insights_prints_key_content():
    out = await format_insights([_fake_insight()])
    assert "Summary: Tree cover loss rose 12%" in out
    assert 'Chart "Annual tree cover loss" (bar)' in out
    assert "x=year, y=loss_ha" in out
    assert "2 data point(s)" in out
    # Small series (< threshold) injects full data table
    assert "Data (2 rows, 1 cols):" in out
    assert "2020" in out
    assert "2021" in out
    assert "Follow-ups: Compare to fires; Break down by driver" in out


def test_format_map_widget_dataset():
    line = _format_map_widget(
        {
            "dataset": {
                "dataset_name": "Tree cover loss",
                "tile_url": "https://tiles.example.com/{z}/{x}/{y}.png",
                "start_date": "2024-01-01",
                "end_date": "2024-12-31",
                "context_layer": "driver",
            }
        }
    )
    assert line == (
        "map: dataset 'Tree cover loss' (2024-01-01–2024-12-31), "
        "context layer driver"
    )
    assert "tile_url" not in line


def test_format_map_widget_imagery():
    line = _format_map_widget(
        {
            "imagery": {
                "tile_url": "https://tiles.example.com/{z}/{x}/{y}.png",
                "target_date": "2024-06-01",
                "aoi_names": ["Paraná", "Santa Catarina"],
            }
        }
    )
    assert line == (
        "map: Sentinel-2 imagery around 2024-06-01 (Paraná, Santa Catarina)"
    )
    assert "tiles.example.com" not in line


def test_format_map_widget_unknown_config():
    assert _format_map_widget({}) is None
    assert _format_map_widget({"default_view": "map"}) is None


def test_format_alerts_widget():
    line = _format_alerts_widget(
        {
            "alerts": {"aoi": {"src_id": "BRA.16_1"}, "days": 30},
            "dataset": {
                "dataset_name": "Integrated alerts",
                "tile_url": "https://tiles.example.com/{z}/{x}/{y}.png",
                "start_date": "2026-09-16",
                "end_date": "2026-10-16",
            },
        }
    )
    assert line == (
        "alerts list and map: Integrated alerts (2026-09-16–2026-10-16)"
    )
    assert "tiles.example.com" not in line


@pytest.mark.asyncio
@pytest.mark.parametrize("widget_type", ["alerts", "fire_alerts"])
async def test_format_dashboard_describes_an_alerts_widget(widget_type):
    widget = SimpleNamespace(
        id=uuid4(),
        widget_type=widget_type,
        position=1,
        section_id=None,
        insight_id=None,
        config={
            "alerts": {"aoi": {"src_id": "BRA.16_1"}, "days": 30},
            "dataset": {
                "dataset_name": "Integrated alerts",
                "start_date": "2026-09-16",
                "end_date": "2026-10-16",
            },
        },
    )
    dashboard = SimpleNamespace(
        id=uuid4(),
        name="Paraná",
        description=None,
        aois=[],
        sections=[],
        widgets=[widget],
    )

    out = await format_dashboard(dashboard)

    assert (
        f"Widget 1 ({widget_type}) {widget.id}: alerts list and map: "
        "Integrated alerts (2026-09-16–2026-10-16)"
    ) in out
    assert "map: dataset" not in out


def test_format_text_widget_renders_the_markdown_body():
    assert _format_text_widget(
        {"text": "  ## Findings\n\nDeforestation up.  "}
    ) == ("## Findings\n\nDeforestation up.")


def test_format_text_widget_empty():
    assert _format_text_widget({}) == "(empty)"
    assert _format_text_widget({"text": "   "}) == "(empty)"


def test_format_text_widget_truncates_a_runaway_note():
    body = "x" * (TEXT_WIDGET_CHAR_LIMIT + 500)
    out = _format_text_widget({"text": body})
    assert out.endswith("… (truncated)")
    assert len(out) == TEXT_WIDGET_CHAR_LIMIT + len("… (truncated)")


@pytest.mark.asyncio
async def test_format_dashboard_summarizes_map_widgets():
    dashboard = SimpleNamespace(
        id=uuid4(),
        name="Paraná",
        description=None,
        aois=[
            SimpleNamespace(
                name="Paraná", source="gadm", subtype="state-province"
            )
        ],
        sections=[],
        widgets=[
            SimpleNamespace(
                id=uuid4(),
                widget_type="map",
                position=0,
                section_id=None,
                insight_id=None,
                config={
                    "dataset": {
                        "dataset_name": "Tree cover loss",
                        "tile_url": "https://t/{z}",
                        "start_date": "2024-01-01",
                        "end_date": "2024-12-31",
                    }
                },
            ),
            SimpleNamespace(
                id=uuid4(),
                widget_type="map",
                position=1,
                section_id=None,
                insight_id=None,
                config={
                    "imagery": {
                        "tile_url": "https://t/{z}",
                        "target_date": "2024-06-01",
                        "aoi_names": ["Paraná"],
                    }
                },
            ),
            SimpleNamespace(
                id=uuid4(),
                widget_type="text",
                position=2,
                section_id=None,
                insight_id=None,
                config={"text": "## Summary\n\nLoss accelerated in 2024."},
            ),
        ],
    )
    out = await format_dashboard(dashboard)
    assert "map: dataset 'Tree cover loss' (2024-01-01–2024-12-31)" in out
    assert "map: Sentinel-2 imagery around 2024-06-01 (Paraná)" in out
    assert "https://t/{z}" not in out
    assert "## Summary\n\nLoss accelerated in 2024." in out
    assert '{"text"' not in out


@pytest.mark.asyncio
async def test_format_dashboard_groups_widgets_under_sections():
    """Ungrouped widgets list first; each section then lists its own."""
    deforestation = SimpleNamespace(
        id=uuid4(),
        title="Deforestation",
        description="Where forest is being lost.",
        position=0,
    )
    fires = SimpleNamespace(
        id=uuid4(), title="Fires", description=None, position=1
    )

    def _note(text, position, section_id):
        return SimpleNamespace(
            id=uuid4(),
            widget_type="text",
            position=position,
            section_id=section_id,
            insight_id=None,
            config={"text": text},
        )

    dashboard = SimpleNamespace(
        id=uuid4(),
        name="Paraná",
        description=None,
        aois=[
            SimpleNamespace(
                name="Paraná", source="gadm", subtype="state-province"
            )
        ],
        sections=[deforestation, fires],
        widgets=[
            _note("Dashboard intro", 0, None),
            _note("Loss accelerated", 0, deforestation.id),
            _note("Burned area fell", 0, fires.id),
        ],
    )
    out = await format_dashboard(dashboard)

    assert (
        f"Section 0: 'Deforestation' ({deforestation.id}) — 1 widget(s)" in out
    )
    assert "Description: Where forest is being lost." in out
    assert f"Section 1: 'Fires' ({fires.id}) — 1 widget(s)" in out
    # The ungrouped note is listed before the first section heading.
    assert out.index("Dashboard intro") < out.index("Section 0")
    assert out.index("Loss accelerated") < out.index("Section 1")
    assert out.index("Section 1") < out.index("Burned area fell")


@pytest.mark.asyncio
async def test_inspect_view_context_loads_insights():
    insight = _fake_insight()
    view = {
        "view_context": {
            "page": "map",
            "visible_insights": [{"id": str(insight.id)}],
        }
    }
    with patch(
        "src.agent.tools.inspect_view_context._load_insights",
        new=AsyncMock(return_value=[insight]),
    ):
        command = await inspect_view_context.coroutine(
            state=view, tool_call_id="t1"
        )
    content = _content(command)
    assert "Visible insights: 1" in content
    assert "Annual tree cover loss" in content
    assert "Summary: Tree cover loss rose 12%" in content


@pytest.mark.asyncio
async def test_inspect_view_context_insight_load_empty():
    view = {"view_context": {"visible_insights": [{"id": str(uuid4())}]}}
    with patch(
        "src.agent.tools.inspect_view_context._load_insights",
        new=AsyncMock(return_value=[]),
    ):
        command = await inspect_view_context.coroutine(
            state=view, tool_call_id="t1"
        )
    assert "none could be loaded" in _content(command)


@pytest.mark.asyncio
async def test_format_chart_data_small_injects_full_table():
    """Series <= threshold renders all rows."""
    chart = SimpleNamespace(
        chart_data=[
            {"year": 2020, "area_ha": 500, "driver": "Agriculture"},
            {"year": 2021, "area_ha": 750, "driver": "Logging"},
        ]
    )
    out = await format_chart_data(chart)
    assert "Data (2 rows, 3 cols):" in out
    assert "2020" in out
    assert "500" in out
    assert "Agriculture" in out
    assert "2021" in out
    assert "Logging" in out


@pytest.mark.asyncio
async def test_format_chart_data_large_renders_stats():
    """Series > threshold renders per-column stats, not rows."""
    big_data = [
        {"year": y, "area_ha": y * 100, "driver": "Ag" if y % 2 else "Fire"}
        for y in range(2000, 2035)
    ]  # 35 rows, > threshold
    chart = SimpleNamespace(chart_data=big_data)
    out = await format_chart_data(chart)
    assert "Data (35 rows)" in out
    assert "per-column stats" in out
    # Numeric stats
    assert "year:" in out
    assert "min 2000" in out
    assert "max 2034" in out
    assert "area_ha:" in out
    assert "min 200000" in out
    # String stats
    assert "driver: 2 distinct" in out


@pytest.mark.asyncio
async def test_format_chart_data_empty():
    """Empty chart_data returns a no-data sentinel."""
    chart = SimpleNamespace(chart_data=[])
    assert await format_chart_data(chart) == "(no data)"


@pytest.mark.asyncio
async def test_format_chart_data_char_limit_fallback():
    """Few rows but many columns/truncated values → falls back to stats if
    the table would exceed the char limit."""
    from src.agent.tools.inspect_view_context import DATA_TABLE_CHAR_LIMIT

    # Build a table that's small in rows but wide enough to exceed the limit.
    wide_cols = [f"col_{i:04d}" for i in range(100)]
    row_data = {col: f"value_{col}" for col in wide_cols}
    chart = SimpleNamespace(chart_data=[row_data] * 10)  # 10 rows, 100 cols
    out = await format_chart_data(chart)
    # Must fall back to stats, not the full table.
    assert "per-column stats" in out
    assert "rows, 100 cols" not in out
    # Total output should be well under the limit.
    assert len(out) < DATA_TABLE_CHAR_LIMIT


@pytest.mark.asyncio
async def test_format_chart_data_skips_meta_columns():
    """aoi_id and aoi_type are excluded from both table and stats."""
    chart = SimpleNamespace(
        chart_data=[
            {"year": 2020, "aoi_id": "BRA.14", "aoi_type": "admin"},
        ]
    )
    out = await format_chart_data(chart)
    assert "aoi_id" not in out
    assert "aoi_type" not in out


@pytest.mark.asyncio
async def test_format_chart_data_all_meta_columns():
    """When only meta-columns exist, reports that fact."""
    chart = SimpleNamespace(
        chart_data=[
            {"aoi_id": "BRA.14", "aoi_type": "admin"},
            {"aoi_id": "BRA.15", "aoi_type": "admin"},
        ]
    )
    out = await format_chart_data(chart)
    assert "all meta-columns" in out


@pytest.mark.asyncio
async def test_format_numeric_stats_integers():
    out = await format_numeric_stats([10, 20, 30])
    assert out == "min 10, max 30, mean 20"


@pytest.mark.asyncio
async def test_format_numeric_stats_floats():
    out = await format_numeric_stats([1.5, 2.5, 3.5])
    assert out == "min 1.5, max 3.5, mean 2.5"


@pytest.mark.asyncio
async def test_format_numeric_stats_with_none_and_non_numeric():
    out = await format_numeric_stats([10, None, "skip", 30])
    assert out == "min 10, max 30, mean 20"


@pytest.mark.asyncio
async def test_format_numeric_stats_all_none():
    out = await format_numeric_stats([None, None])
    assert out == "(no numeric values)"


@pytest.mark.asyncio
async def test_format_numeric_stats_truncated_mean():
    """Non-integer mean is formatted to 2 decimal places."""
    out = await format_numeric_stats([1, 2, 4])
    assert "mean 2.33" in out
