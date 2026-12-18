"""The chain tools over MCP: the result split on the server, the ToolMessage
on the agent, and what the interceptor adds to a call."""

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.types import Command

from src.agent.display_state import DISPLAY_KWARG
from src.agent.tools import chain_mcp
from src.agent.tools.chain_mcp import _args, _headers, to_tool_message
from src.shared.request_context import set_current_bearer
from src.zeno_mcp.results import command_result, tool_result

BRAZIL = {"name": "Brazil", "aois": [{"source": "gadm", "src_id": "BRA"}]}


def test_a_command_becomes_text_for_the_model_and_a_payload():
    command = Command(
        update={
            "aoi_selection": BRAZIL,
            "messages": [
                ToolMessage(
                    "Selected AOIs",
                    tool_call_id="mcp",
                    response_metadata={"msg_type": "human_feedback"},
                )
            ],
        }
    )
    result = command_result(command, {"aoi_ids": ["gadm:BRA"]})

    assert result.content[0].text == "Selected AOIs"
    assert result.structuredContent == {
        "aoi_selection": BRAZIL,
        "aoi_ids": ["gadm:BRA"],
        "msg_type": "human_feedback",
    }
    # The text never holds the payload.
    assert "BRA" not in result.content[0].text


def test_the_agent_puts_the_payload_on_the_artifact():
    result = tool_result(
        "Pulled.", {"statistics_id": "s1"}, msg_type="human_feedback"
    )
    message = to_tool_message(result, "pull_data", "call-7")

    assert message.content == "Pulled."
    assert message.tool_call_id == "call-7"
    assert message.name == "pull_data"
    assert message.artifact == {"statistics_id": "s1"}
    assert message.response_metadata == {"msg_type": "human_feedback"}
    assert message.status == "success"


def test_an_error_result_is_an_error_message():
    message = to_tool_message(
        tool_result("No user.", is_error=True), "pull_data", "c"
    )
    assert message.status == "error"
    assert message.artifact is None


def test_pick_dataset_gets_the_user_message_and_the_current_aoi_ids():
    state = {
        "messages": [
            ToolMessage(
                "ok", tool_call_id="c", artifact={"aoi_selection": BRAZIL}
            ),
            HumanMessage("tree cover loss there"),
        ]
    }
    args = _args("pick_dataset", {"query": "tcl"}, state)

    assert args["user_message"] == "tree cover loss there"
    assert args["aoi_ids"] == ["gadm:BRA"]


def test_explicit_aoi_ids_are_kept():
    state = {
        "messages": [
            HumanMessage(
                "ui",
                additional_kwargs={DISPLAY_KWARG: {"aoi_selection": BRAZIL}},
            )
        ]
    }
    args = _args(
        "pick_dataset", {"query": "q", "aoi_ids": ["gadm:PER"]}, state
    )
    assert args["aoi_ids"] == ["gadm:PER"]


def test_other_tools_get_their_arguments_unchanged():
    assert _args("pull_data", {"query": "q"}, {}) == {"query": "q"}


def test_the_headers_carry_the_user_thread_language_and_profile(monkeypatch):
    set_current_bearer("token-1")
    chain_mcp.set_agent_profile("default")
    monkeypatch.setattr(
        chain_mcp.structlog.contextvars,
        "get_contextvars",
        lambda: {"thread_id": "t-1"},
    )
    headers = _headers({"language": "es"})

    assert headers == {
        "Authorization": "Bearer token-1",
        "X-Zeno-Thread-Id": "t-1",
        "X-Zeno-Language": "es",
        "X-Zeno-Profile": "default",
    }


def test_the_tool_definitions_come_from_the_server_in_process():
    import asyncio

    tools = asyncio.run(chain_mcp.chain_tools())
    assert {t.name for t in tools} == chain_mcp.CHAIN_TOOLS
    assert all(t.response_format == "content_and_artifact" for t in tools)


async def test_without_a_bearer_token_the_agent_keeps_the_local_tools():
    """The CLI and the agent tests have no user token for the server."""
    set_current_bearer(None)
    local = [object(), object()]
    assert await chain_mcp.with_chain_tools(local) == local  # type: ignore[arg-type]


async def test_the_agent_calls_the_mounted_app_in_process():
    """The in-process call reaches the server with a non-localhost Host
    header: FastMCP's default DNS rebinding check answered it with a 421,
    as it would every call behind the API's own host."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from src.zeno_mcp.server import mcp_server

    async with mcp_server.session_manager.run():
        async with streamablehttp_client(
            chain_mcp.IN_PROCESS_URL,
            httpx_client_factory=chain_mcp._in_process_client,
        ) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(
                    "pull_data",
                    {
                        "query": "q",
                        "aoi_ids": ["gadm:BRA"],
                        "dataset_ref": "4",
                    },
                )
    # The server answered: with no token it refuses the call.
    assert result.isError
    assert "Bearer" in result.content[0].text
