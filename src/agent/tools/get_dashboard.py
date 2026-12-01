"""get_dashboard: one of the user's dashboards, by default the one on screen,
with its area and whether its alerts are monitored."""

from typing import Annotated, Optional

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from src.agent.tool_spec import ToolCategory, ToolSpec
from src.agent.tools.common import require_current_user_id
from src.agent.tools.list_monitored_dashboards import monitored_dashboards


@tool("get_dashboard")
async def get_dashboard(
    dashboard_id: Optional[str] = None,
    state: Annotated[Optional[dict], InjectedState] = None,
) -> str:
    """Get one of the user's dashboards: its area, the aoi to analyze it with,
    and the datasets whose alerts are monitored for it. Without a
    dashboard_id, the dashboard the user is looking at."""
    user_id = require_current_user_id("get_dashboard")
    view_context = (state or {}).get("view_context") or {}
    target = dashboard_id or view_context.get("dashboard_id")
    if not target:
        return "No dashboard is on screen; give a dashboard_id."
    return await monitored_dashboards.get(user_id, target)


SPEC = ToolSpec(
    tool=get_dashboard,
    category=ToolCategory.PRIMITIVE,
    prompt_fragment=(
        "- get_dashboard(dashboard_id?): one dashboard, by default the one on "
        "screen, with its area and whether its alerts are monitored."
    ),
)
