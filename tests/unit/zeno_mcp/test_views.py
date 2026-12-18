"""The MCP Apps views: every chain tool points at a view the server serves,
each view is one self-contained HTML document, and each tool result carries
the shape its view draws. Ported from wri/project-zeno#873."""

import re
import shutil

# Runs node on the joined view script: fixed arguments, no shell.
import subprocess  # nosec B404

import pytest
from langchain_core.messages import ToolMessage
from langgraph.types import Command
from mcp.shared.memory import create_connected_server_and_client_session

from src.agent.datasets.curated_only import CURATED_ONLY_DATASET_IDS
from src.agent.tools.chain_mcp import to_tool_message
from src.agent.tools.pull_data import PullOutcome
from src.zeno_mcp import server
from src.zeno_mcp.caller import Caller
from src.zeno_mcp.results import (
    CHART_ROWS_META,
    tool_result,
    withhold_chart_rows,
)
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
    data_view,
    datasets_view,
)
from src.zeno_mcp.views.script_scope import (
    directives_in,
    expected_directives,
    script_files,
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


async def test_a_view_is_served_with_its_csp():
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
    # No view writes to the clipboard.
    assert "permissions" not in ui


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


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs node")
@pytest.mark.parametrize("name", list(VIEWS))
def test_a_view_script_parses(name, tmp_path):
    page = render_view(name)
    script = page.split("<script>", 1)[1].rsplit("</script>", 1)[0]
    path = tmp_path / f"{name}.js"
    path.write_text(script)
    result = subprocess.run(  # nosec B603: fixed arguments, no shell
        [str(NODE), "--check", str(path)], capture_output=True, text=True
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


PULL = {
    "id": "s1",
    "dataset_id": 4,
    "dataset_name": "Tree cover loss",
    "aoi_names": ["Pará"],
    "aoi_ids": ["BRA.14_1"],
    "aoi_sources": ["gadm"],
}


def test_columns_become_rows_and_the_view_caps_them():
    raw = {
        "year": list(range(MAX_VIEW_ROWS + 5)),
        "area_ha": [1.0] * (MAX_VIEW_ROWS + 5),
        # One value in place of a column applies to every row.
        "aoi_type": "admin",
    }
    view = data_view(PULL, raw, date_range_clamped=True)
    assert view["rows"][0] == {"year": 0, "area_ha": 1.0, "aoi_type": "admin"}
    assert not view["withheld"]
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


CURATED_ONLY_ID = min(CURATED_ONLY_DATASET_IDS)
CHART = {"title": "Loss", "type": "bar", "data": [{"year": 2020}]}


def test_a_curated_only_pull_sends_no_rows():
    view = data_view({**PULL, "dataset_id": CURATED_ONLY_ID}, {"year": [2020]})
    assert view["withheld"]
    assert view["rows"] == []


def test_curated_only_charts_send_no_rows_and_others_are_capped():
    many = {**CHART, "data": [{"year": y} for y in range(MAX_VIEW_ROWS + 1)]}
    update = {"charts_data": [many]}

    view = charts_view(update, PULL)
    assert len(view["charts"][0]["chart_data"]) == MAX_VIEW_ROWS
    assert not view["withheld"]

    view = charts_view(update, {**PULL, "dataset_id": CURATED_ONLY_ID})
    assert view["withheld"]
    assert view["charts"][0]["chart_data"] == []


def test_withheld_chart_rows_reach_the_agent_artifact_only():
    result = withhold_chart_rows(tool_result("ok", {"charts_data": [CHART]}))

    # An external host's model reads the structured content: no rows there.
    assert result.structuredContent["charts_data"][0]["data"] == []
    assert result.meta[CHART_ROWS_META] == [CHART]
    # The agent puts them back for the frontend.
    message = to_tool_message(result, "generate_insights", "c")
    assert message.artifact == {"charts_data": [CHART]}


def test_a_dataset_pick_with_nothing_to_show_has_no_cards():
    assert datasets_view({}) == {"datasets": []}


def test_an_aoi_choice_keeps_the_option_texts():
    view = areas_view(
        {"nudge": {"type": "aoi_choice", "options": ["a"], "data": [PARA]}}
    )
    assert view["options"] == ["a"]


def _keys_read(filename: str) -> set[str]:
    text = (VIEW_DIR / filename).read_text()
    return set(re.findall(r"\bdata\.([a-z_]+)", text))


def _sample_payloads() -> dict[str, list[dict]]:
    """Each view script and the payload shapes its tool sends."""
    return {
        "areas.js": [
            areas_view({}),
            areas_view({"nudge": {"type": "aoi_choice"}}),
        ],
        "datasets.js": [
            datasets_view({"dataset": {"dataset_id": 4}}),
            datasets_view({"nudge": {"type": "dataset_choice"}}),
        ],
        "data.js": [data_view(PULL, {})],
        "charts-view.js": [charts_view({}, PULL)],
    }


def test_a_view_reads_only_keys_that_a_payload_has():
    """The view scripts came from another server: a key that no payload has
    is a branch that never runs."""
    sent = {}
    for script, payloads in _sample_payloads().items():
        sent[script] = {key for payload in payloads for key in payload}
        assert _keys_read(script) <= sent[script], script
    # components.js holds the pieces the views share (pullMeta and so on).
    assert _keys_read("components.js") <= set().union(*sent.values())


async def test_the_pull_data_tool_puts_the_view_in_the_structured_content(
    monkeypatch,
):
    async def pull(**kwargs):
        return PullOutcome(
            message="Pulled.",
            statistics=PULL,
            aoi_selection={"name": "Pará", "aois": [PARA]},
            dataset={"dataset_id": 4},
            start_date="2020-01-01",
            end_date="2020-12-31",
            raw={"year": [2020]},
        )

    monkeypatch.setattr(server, "_caller", _fake_caller)
    monkeypatch.setattr(server, "pull", pull)
    result = await server.pull_data(
        query="loss", aoi_ids=["gadm:BRA.14_1"], dataset_ref="4", ctx=None
    )

    assert result.structuredContent["statistics_id"] == "s1"
    assert result.structuredContent["view"]["rows"] == [{"year": 2020}]


async def test_generate_insights_withholds_curated_only_rows(monkeypatch):
    async def load_pulls(ids, tool_call_id):
        return [{**PULL, "dataset_id": CURATED_ONLY_ID}]

    async def generate(**kwargs):
        return Command(
            update={
                "charts_data": [CHART],
                "messages": [ToolMessage("Insight.", tool_call_id="mcp")],
            }
        )

    monkeypatch.setattr(server, "_caller", _fake_caller)
    monkeypatch.setattr(server, "load_pulls", load_pulls)
    monkeypatch.setattr(server, "generate", generate)
    result = await server.generate_insights(
        query="loss", statistics_ids=["s1"], ctx=None
    )

    assert result.structuredContent["charts_data"][0]["data"] == []
    assert result.structuredContent["view"]["withheld"]
    assert result.meta[CHART_ROWS_META] == [CHART]


async def _fake_caller(ctx):
    return Caller(user_id="u1", thread_id=None, language="en")


@pytest.mark.parametrize("filename", script_files())
def test_a_view_script_declares_the_names_it_shares(filename):
    """The ESLint ``global`` and ``exported`` comments of each script list
    the names it uses from the shared scripts and the names it gives them
    (``src/zeno_mcp/views/script_scope.py``)."""
    assert directives_in(filename) == expected_directives()[filename]
