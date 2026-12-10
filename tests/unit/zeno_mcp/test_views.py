"""The MCP Apps views: every chain tool points at a view the server serves,
each view is one self-contained HTML document, and each tool result carries
the shape its view draws. Ported from wri/project-zeno#873."""

import re
import shutil
import subprocess

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from src.agent.tools.chain_mcp import to_tool_message
from src.zeno_mcp.results import tool_result
from src.zeno_mcp.server import mcp_server
from src.zeno_mcp.views import (
    LOGOS,
    SHARED_SCRIPTS,
    TOOL_VIEWS,
    UI_MIME_TYPE,
    VIEW_DIR,
    VIEWS,
    render_view,
    view_uri,
)
from src.zeno_mcp.views.payloads import (
    MAX_VIEW_ROWS,
    areas_view,
    charts_view,
    columns_to_rows,
    data_view,
    datasets_view,
)


async def test_every_chain_tool_points_at_a_served_view():
    async with create_connected_server_and_client_session(
        mcp_server._mcp_server
    ) as client:
        tools = (await client.list_tools()).tools
        resources = {
            str(r.uri): r for r in (await client.list_resources()).resources
        }
    assert {t.name for t in tools} == set(TOOL_VIEWS)
    for tool in tools:
        uri = tool.meta["ui"]["resourceUri"]
        assert uri == view_uri(TOOL_VIEWS[tool.name])
        assert resources[uri].mimeType == UI_MIME_TYPE


async def test_a_view_is_served_with_its_csp_and_clipboard():
    async with create_connected_server_and_client_session(
        mcp_server._mcp_server
    ) as client:
        [content] = (await client.read_resource(view_uri("charts"))).contents
    assert content.mimeType == UI_MIME_TYPE
    assert content.text == render_view("charts")
    ui = content.meta["ui"]
    assert ui["csp"]["resourceDomains"] == [
        "https://fonts.googleapis.com",
        "https://fonts.gstatic.com",
    ]
    assert ui["permissions"] == {"clipboardWrite": {}}


@pytest.mark.parametrize("name", list(VIEWS))
def test_a_view_inlines_its_css_and_scripts(name):
    page = render_view(name)
    _, script = VIEWS[name]
    for filename in ("base.css", *SHARED_SCRIPTS, script, *LOGOS):
        assert (VIEW_DIR / filename).read_text().strip()[-200:] in page
    # The sandboxed iframe loads nothing but the fonts its CSP allows.
    assert not re.search(r"<script[^>]+src=", page)
    assert not re.search(r"<link[^>]+href=", page)
    hosts = set(re.findall(r"url\([\"']?(https?://[^/\"')]+)", page))
    assert hosts <= {"https://fonts.googleapis.com"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("name", list(VIEWS))
def test_a_view_script_parses(name, tmp_path):
    page = render_view(name)
    script = page.split("<script>", 1)[1].rsplit("</script>", 1)[0]
    path = tmp_path / f"{name}.js"
    path.write_text(script)
    result = subprocess.run(
        ["node", "--check", str(path)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


PARA = {
    "name": "Pará, Brazil",
    "source": "gadm",
    "src_id": "BRA.14_1",
    "subtype": "state-province",
}


def test_the_areas_view_gets_cards_with_aoi_ids():
    view = areas_view({"aoi_selection": {"name": "Pará", "aois": [PARA]}})
    assert view["selection_name"] == "Pará"
    assert view["areas"] == [
        {
            "name": "Pará, Brazil",
            "source": "gadm",
            "subtype": "state-province",
            "aoi_id": "gadm:BRA.14_1",
        }
    ]


def test_an_aoi_choice_becomes_candidates():
    view = areas_view(
        {"nudge": {"type": "aoi_choice", "options": ["a"], "data": [PARA]}}
    )
    assert view["candidates"][0]["aoi_id"] == "gadm:BRA.14_1"
    assert view["areas"] == []


def test_the_dataset_view_has_the_catalog_details_and_the_pick():
    view = datasets_view(
        {
            "dataset": {
                "dataset_id": 4,
                "dataset_name": "Tree cover loss",
                "context_layer": "primary_forest",
            }
        }
    )
    assert view["dataset_name"] == "Tree cover loss"
    assert view["card"]
    assert view["selected_context_layer"] == "primary_forest"
    assert any(
        layer["value"] == "primary_forest" for layer in view["context_layers"]
    )
    assert view["choices"] is None


def test_a_dataset_choice_keeps_the_option_texts():
    view = datasets_view(
        {
            "nudge": {
                "type": "dataset_choice",
                "options": ["Use tree cover loss"],
                "data": [{"dataset_id": 4, "dataset_name": "Tree cover loss"}],
            }
        }
    )
    assert view["options"] == ["Use tree cover loss"]
    assert view["datasets"][0]["dataset_id"] == 4


def test_columns_become_rows_and_the_view_caps_them():
    raw = {
        "year": list(range(MAX_VIEW_ROWS + 5)),
        "area_ha": [1.0] * (MAX_VIEW_ROWS + 5),
    }
    rows = columns_to_rows(raw)
    assert rows[0] == {"year": 0, "area_ha": 1.0}
    view = data_view(
        {
            "id": "s1",
            "dataset_name": "Tree cover loss",
            "aoi_names": ["Pará"],
            "aoi_ids": ["BRA.14_1"],
            "aoi_sources": ["gadm"],
        },
        rows,
        date_range_clamped=True,
    )
    assert view["row_count"] == MAX_VIEW_ROWS + 5
    assert len(view["rows"]) == MAX_VIEW_ROWS
    assert view["rows_truncated"]
    assert view["areas"] == [{"name": "Pará", "aoi_id": "gadm:BRA.14_1"}]
    assert view["date_range_clamped"]


def test_the_charts_view_renames_the_chart_fields():
    view = charts_view(
        {
            "insight": "Loss fell.",
            "codeact_parts": [],
            "charts_data": [
                {
                    "title": "Loss",
                    "type": "bar",
                    "data": [{"year": 2020}],
                    "xAxis": "year",
                    "yAxis": "area_ha",
                }
            ],
        },
        {"dataset_name": "Tree cover loss"},
    )
    assert view["curated"]
    assert view["charts"][0]["chart_type"] == "bar"
    assert view["charts"][0]["x_axis"] == "year"
    assert view["dataset_name"] == "Tree cover loss"


def test_the_agent_drops_the_view_from_the_artifact():
    result = tool_result("ok", {"statistics_id": "s1", "view": {"rows": [1]}})
    message = to_tool_message(result, "pull_data", "c")
    assert message.artifact == {"statistics_id": "s1"}
