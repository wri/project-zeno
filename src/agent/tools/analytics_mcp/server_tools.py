from typing import Awaitable, Callable, Iterable, Optional

from langchain_core.tools import BaseTool

LoadTools = Callable[[], Awaitable[list[BaseTool]]]


class AnalyticsServerTools:
    """Tools of the analytics API's MCP server, bound with the server's own
    names, descriptions and arguments. The server is asked for its tools
    once, the first time a profile needs one, since they only change when it
    is deployed."""

    def __init__(self, load_tools: LoadTools):
        self.load_tools = load_tools
        self.tools: Optional[list[BaseTool]] = None

    async def named(self, names: Iterable[str]) -> list[BaseTool]:
        wanted = set(names)
        if not wanted:
            return []
        if self.tools is None:
            self.tools = await self.load_tools()
        return [tool for tool in self.tools if tool.name in wanted]
