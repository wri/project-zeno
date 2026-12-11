from typing import Awaitable, Callable, Iterable, Optional

from langchain_core.tools import BaseTool

from src.shared.logging_config import get_logger

logger = get_logger(__name__)

LoadTools = Callable[[], Awaitable[list[BaseTool]]]


class AnalyticsMcpServerTools:
    """Tools of the analytics API's MCP server, bound with the server's own
    names, descriptions and arguments. The server is asked for its tools
    once, the first time a profile needs one, since they only change when it
    is deployed. While the server cannot be reached, the profile gets none of
    its tools, and the server is asked again on the next request."""

    def __init__(self, load_tools: LoadTools):
        self.load_tools = load_tools
        self.tools: Optional[list[BaseTool]] = None

    async def named(self, names: Iterable[str]) -> list[BaseTool]:
        """The server's tools whose names are in `names`, loading the
        server's tools on the first call."""
        wanted = set(names)
        if not wanted:
            return []
        if self.tools is None:
            try:
                self.tools = await self.load_tools()
            except Exception as error:
                logger.warning("analytics_mcp_unavailable", error=str(error))
                return []
        return [tool for tool in self.tools if tool.name in wanted]
