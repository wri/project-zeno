"""list_monitored_dashboards: the user's dashboards and their monitoring, so
the agent can run analyses for them with the analytics API's tools."""

from langchain_core.tools import tool

from src.agent.tool_spec import ToolCategory, ToolSpec
from src.agent.tools.common import require_current_user_id
from src.api.repositories.monitored_dashboards_repository import (
    PostgresMonitoredDashboards,
)
from src.api.services.monitored_dashboards import MonitoredDashboards

monitored_dashboards = MonitoredDashboards(PostgresMonitoredDashboards())


@tool("list_monitored_dashboards")
async def list_monitored_dashboards() -> str:
    """List the user's dashboards, the area of each and the datasets whose
    alerts are monitored for it."""
    user_id = require_current_user_id("list_monitored_dashboards")
    return await monitored_dashboards.list(user_id)


SPEC = ToolSpec(
    tool=list_monitored_dashboards,
    category=ToolCategory.PRIMITIVE,
    prompt_fragment=(
        "- list_monitored_dashboards(): the user's dashboards, their areas "
        "and whether their alerts are monitored."
    ),
)
