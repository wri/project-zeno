from langchain_core.tools import tool

from src.agent.tools.analytics_mcp.server_tools import AnalyticsMcpServerTools


@tool
def search_areas(name: str) -> str:
    """Find areas."""
    return name


@tool
def run_analysis(dataset: str) -> str:
    """Run an analysis."""
    return dataset


class Server:
    def __init__(self):
        self.loads = 0

    async def load(self):
        self.loads += 1
        return [search_areas, run_analysis]


async def test_binds_only_the_named_tools_and_lists_them_once():
    server = Server()
    tools = AnalyticsMcpServerTools(server.load)

    first = await tools.named(("search_areas",))
    second = await tools.named(("search_areas",))

    assert [t.name for t in first] == ["search_areas"]
    assert second == first
    assert server.loads == 1


async def test_profiles_without_mcp_server_tools_never_reach_the_server():
    server = Server()

    assert await AnalyticsMcpServerTools(server.load).named(()) == []
    assert server.loads == 0


class UnreachableThenUpServer(Server):
    async def load(self):
        self.loads += 1
        if self.loads == 1:
            raise ConnectionError("analytics API unreachable")
        return [search_areas, run_analysis]


async def test_an_unreachable_server_binds_no_tools_and_is_asked_again():
    server = UnreachableThenUpServer()
    tools = AnalyticsMcpServerTools(server.load)

    assert await tools.named(("run_analysis",)) == []
    assert [t.name for t in await tools.named(("run_analysis",))] == [
        "run_analysis"
    ]
