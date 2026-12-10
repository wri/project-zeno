"""The MCP server of the analysis chain, mounted on the API at ``/mcp``.

Four tools, with the names and descriptions the agent has always used:
``pick_aoi``, ``pick_dataset``, ``pull_data`` and ``generate_insights``. The
selection passes between them as ids that the model copies: ``aoi_ids``
(``source:src_id``), a ``dataset_ref`` and ``statistics_ids``
(``src/agent/selection_refs.py``). No tool reads or writes agent state.

The caller's identity, thread, language and agent profile come from the
request headers (``src/zeno_mcp/caller.py``).
"""

from typing import Any, Literal, Optional

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import CallToolResult
from starlette.requests import Request

from src.agent.agent_config import default_registry
from src.agent.prompts.tool_descriptions import TOOL_DESCRIPTIONS
from src.agent.selection_refs import (
    SelectionRefError,
    format_aoi_ref,
    format_dataset_ref,
    resolve_aois,
)
from src.agent.subagents.analyst.tool import ChartRoute, generate
from src.agent.subagents.analyst.tool import (
    generate_insights as local_generate_insights,
)
from src.agent.subagents.pick_aoi.tool import AreaOfInterestType, Geocoder
from src.agent.subagents.pick_dataset.tool import DatasetSelector
from src.agent.tool_spec import set_bound_availability
from src.agent.tools.pull_data import pull
from src.agent.tools.pull_data import pull_data as local_pull_data
from src.api.repositories.statistics_reader import load_statistics
from src.shared.logging_config import get_logger
from src.zeno_mcp.caller import Caller, Unauthenticated, bind_caller
from src.zeno_mcp.results import command_result, tool_result
from src.zeno_mcp.views import register_views, tool_meta
from src.zeno_mcp.views.payloads import (
    areas_view,
    charts_view,
    columns_to_rows,
    data_view,
    datasets_view,
)

logger = get_logger(__name__)

PROFILE_HEADER = "x-zeno-profile"
# The tool cores build ToolMessages, which need a tool call id. The MCP
# result keeps only their content; the client sets its own id.
CORE_CALL_ID = "mcp"

INSTRUCTIONS = (
    "Global Nature Watch analysis tools. Call pick_aoi to resolve the area "
    "and pick_dataset to choose the dataset; each returns ids. Pass the "
    "aoi_ids, the selection_name and the dataset_ref to pull_data, then the "
    "statistics_id it returns to generate_insights. Copy every id exactly."
)

mcp_server = FastMCP(
    name="Zeno analysis",
    instructions=INSTRUCTIONS,
    # One HTTP request per call, answered with JSON: no session to keep
    # between the agent's calls, and no event stream to hold open.
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
)
# The MCP Apps views (ui://gnw/*.html) that hosts draw for the results.
register_views(mcp_server)


async def _caller(ctx: Context) -> Caller:
    caller = await bind_caller(ctx)
    # The profile decides which datasets the selection may offer and pull.
    request = getattr(ctx.request_context, "request", None)
    profile = (
        request.headers.get(PROFILE_HEADER)
        if isinstance(request, Request)
        else None
    )
    set_bound_availability(default_registry.resolve(profile).availability())
    return caller


def _refused(error: Exception) -> CallToolResult:
    return tool_result(str(error), is_error=True)


@mcp_server.tool(
    name="pick_aoi",
    meta=tool_meta("pick_aoi"),
    description=TOOL_DESCRIPTIONS["pick_aoi"],
    structured_output=False,
)
async def pick_aoi(
    question: str,
    ctx: Context,
    area_of_interest: Optional[AreaOfInterestType] = None,
) -> CallToolResult:
    try:
        caller = await _caller(ctx)
    except Unauthenticated as e:
        return _refused(e)
    command = await Geocoder().resolve(
        question, area_of_interest, CORE_CALL_ID, caller.language
    )
    extra: dict[str, Any] = {}
    selection = (command.update or {}).get("aoi_selection")
    if selection:
        extra["aoi_ids"] = [format_aoi_ref(a) for a in selection["aois"]]
    extra["view"] = areas_view(command.update or {})
    return command_result(command, extra)


@mcp_server.tool(
    name="pick_dataset",
    meta=tool_meta("pick_dataset"),
    description=TOOL_DESCRIPTIONS["pick_dataset"]
    + " Pass the `aoi_ids` of the area when there is one: some context "
    "layers cover only some regions.",
    structured_output=False,
)
async def pick_dataset(
    query: str,
    ctx: Context,
    aoi_ids: Optional[list[str]] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    user_message: Optional[str] = None,
) -> CallToolResult:
    try:
        caller = await _caller(ctx)
        aois = await resolve_aois(aoi_ids) if aoi_ids else None
    except (Unauthenticated, SelectionRefError) as e:
        return _refused(e)
    command = await DatasetSelector().resolve(
        query,
        aoi_selection={"aois": aois} if aois else None,
        start_date=start_date,
        end_date=end_date,
        tool_call_id=CORE_CALL_ID,
        language=caller.language,
        user_message=user_message,
    )
    extra: dict[str, Any] = {}
    dataset = (command.update or {}).get("dataset")
    if dataset:
        extra["dataset_ref"] = format_dataset_ref(dataset)
    extra["view"] = datasets_view(command.update or {})
    return command_result(command, extra)


@mcp_server.tool(
    name="pull_data",
    meta=tool_meta("pull_data"),
    description=local_pull_data.description,
    structured_output=False,
)
async def pull_data(
    query: str,
    aoi_ids: list[str],
    dataset_ref: str,
    ctx: Context,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    change_over_time_query: bool = False,
    selection_name: Optional[str] = None,
) -> CallToolResult:
    try:
        caller = await _caller(ctx)
    except Unauthenticated as e:
        return _refused(e)
    outcome = await pull(
        aoi_ids=aoi_ids,
        dataset_ref=dataset_ref,
        query=query,
        start_date=start_date,
        end_date=end_date,
        change_over_time_query=change_over_time_query,
        selection_name=selection_name,
        language=caller.language,
        thread_id=caller.thread_id,
    )
    if outcome.feedback:
        return tool_result(outcome.message, msg_type="human_feedback")
    statistics = outcome.statistics or {}
    return tool_result(
        outcome.message,
        {
            "statistics": [statistics],
            "statistics_id": statistics.get("id"),
            "aoi_selection": outcome.aoi_selection,
            "dataset": outcome.dataset,
            "start_date": outcome.start_date,
            "end_date": outcome.end_date,
            "view": data_view(
                statistics,
                columns_to_rows(outcome.raw),
                outcome.date_range_clamped,
            ),
        },
    )


@mcp_server.tool(
    name="generate_insights",
    meta=tool_meta("generate_insights"),
    description=local_generate_insights.description,
    structured_output=False,
)
async def generate_insights(
    query: str,
    statistics_ids: list[str],
    ctx: Context,
    chart: Literal["standard", "custom"] = "standard",
) -> CallToolResult:
    try:
        caller = await _caller(ctx)
    except Unauthenticated as e:
        return _refused(e)
    route: ChartRoute = chart
    command = await generate(
        query=query,
        statistics_ids=statistics_ids,
        chart=route,
        language=caller.language,
        tool_call_id=CORE_CALL_ID,
    )
    update = command.update or {}
    pull = None
    if update.get("charts_data"):
        # The pull the charts come from, for the view's areas and dates.
        pulls = await load_statistics(statistics_ids[-1:], caller.user_id)
        pull = pulls[0] if pulls else None
    return command_result(command, {"view": charts_view(update, pull)})


def build_app():
    """The ASGI app for ``/mcp``. Its session manager runs in the API's
    lifespan (``mcp_server.session_manager.run()``)."""
    return mcp_server.streamable_http_app()


class ExactMountPath:
    """Serve a mount's bare path (``/mcp``) without the ``/mcp/`` redirect.

    Starlette answers ``/mcp`` with a 307 to ``/mcp/``, and not every MCP
    client follows it."""

    def __init__(self, app, path: str):
        self.app = app
        self.path = path.rstrip("/")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == self.path:
            scope = {**scope, "path": self.path + "/"}
        await self.app(scope, receive, send)
