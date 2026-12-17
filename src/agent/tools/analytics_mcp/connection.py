"""The connection to the analytics API's MCP server."""

import os

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import load_mcp_tools

from src.agent.datasets.handlers.analytics_handler import analytics_api_headers
from src.agent.tools.analytics_mcp.server_tools import AnalyticsMcpServerTools


def analytics_mcp_url() -> str:
    base_url = os.getenv(
        "ANALYTICS_API_BASE_URL", "https://analytics.globalnaturewatch.org"
    )
    return os.getenv("ANALYTICS_MCP_URL", base_url.rstrip("/") + "/mcp/")


def authorization_headers() -> dict[str, str]:
    """The analytics API credentials. The MCP client sets its own content
    headers."""
    headers = analytics_api_headers()
    return {
        "Authorization": headers["Authorization"],
        "X-environment": headers["X-environment"],
    }


async def load_analytics_tools() -> list[BaseTool]:
    """The server's tools. Each call to one opens its own connection."""
    return await load_mcp_tools(
        None,
        connection={
            "transport": "streamable_http",
            "url": analytics_mcp_url(),
            "headers": authorization_headers(),
        },
    )


analytics_mcp_server_tools = AnalyticsMcpServerTools(load_analytics_tools)
