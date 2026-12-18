"""The analysis chain tools, called over MCP.

``pick_aoi``, ``pick_dataset``, ``pull_data`` and ``generate_insights`` run
in the MCP server ``src/zeno_mcp``. The agent loads them with
``langchain-mcp-adapters`` and calls them like any MCP client. The calls go
to the API's own ``/mcp`` app in process (an ASGI transport): the same HTTP
requests and headers as an external client, with no network hop. Set
``ZENO_MCP_URL`` to call a server at that URL instead.
They write no agent state: each result becomes one ``ToolMessage`` whose
content is the message for the model and whose artifact is the display
payload that the frontend shows and that ``display_state`` reads.

The tool definitions come from the server object in this process, so
building the agent makes no network call.

The server needs the user's bearer token to know the caller. A run without
one (the CLI, the agent tests) keeps the local tools, which call the same
tool cores in process and write their display payload to the state.

One interceptor adds to each call what the server cannot know:

- the headers: the user's bearer token, the thread, the language and the
  agent profile (``src/zeno_mcp/caller.py``);
- for ``pick_dataset``: the user's latest message, and the current
  ``aoi_ids`` when the model gives none (context layers depend on the area).
"""

from contextvars import ContextVar
from typing import Any, Optional

import httpx
import structlog
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.interceptors import MCPToolCallRequest
from langchain_mcp_adapters.tools import convert_mcp_tool_to_langchain_tool

from src.agent.display_state import display_state
from src.agent.language import DEFAULT_LANGUAGE
from src.agent.selection_refs import format_aoi_ref
from src.shared.config import SharedSettings
from src.shared.logging_config import get_logger
from src.shared.request_context import current_bearer
from src.zeno_mcp.results import CHART_ROWS_META

logger = get_logger(__name__)

CHAIN_TOOLS = frozenset(
    {"pick_aoi", "pick_dataset", "pull_data", "generate_insights"}
)
SERVER_NAME = "zeno"

_agent_profile: ContextVar[Optional[str]] = ContextVar(
    "agent_profile", default=None
)


def set_agent_profile(name: Optional[str]) -> None:
    """Bind the agent profile of this request; the MCP server applies the
    same profile (which datasets it may offer)."""
    _agent_profile.set(name)


# The URL of the in-process calls. The ASGI transport ignores the host.
IN_PROCESS_URL = "http://zeno-mcp/"


def _in_process_client(
    headers: Optional[dict[str, str]] = None,
    timeout: Optional[httpx.Timeout] = None,
    auth: Optional[httpx.Auth] = None,
) -> httpx.AsyncClient:
    """An HTTP client that sends its requests to the ``/mcp`` app of this
    process (``McpHttpClientFactory``)."""
    # Deferred: the server imports the agent's tool cores.
    from src.zeno_mcp.server import mcp_app

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mcp_app),
        headers=headers,
        timeout=timeout or httpx.Timeout(30.0, read=300.0),
        auth=auth,
    )


def _connection() -> dict[str, Any]:
    if SharedSettings.zeno_mcp_url:
        return {
            "transport": "streamable_http",
            "url": SharedSettings.zeno_mcp_url,
        }
    return {
        "transport": "streamable_http",
        "url": IN_PROCESS_URL,
        "httpx_client_factory": _in_process_client,
    }


def _headers(state: dict) -> dict[str, str]:
    headers: dict[str, str] = {}
    token = current_bearer()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    thread_id = structlog.contextvars.get_contextvars().get("thread_id")
    if thread_id:
        headers["X-Zeno-Thread-Id"] = str(thread_id)
    headers["X-Zeno-Language"] = state.get("language") or DEFAULT_LANGUAGE
    profile = _agent_profile.get()
    if profile:
        headers["X-Zeno-Profile"] = profile
    return headers


def _args(name: str, args: dict[str, Any], state: dict) -> dict[str, Any]:
    if name != "pick_dataset":
        return args
    # Deferred: the subagents package imports this module's neighbours.
    from src.agent.subagents.pick_dataset.tool import latest_user_message

    args = {**args, "user_message": latest_user_message(state.get("messages"))}
    if not args.get("aoi_ids"):
        selection = display_state(state).get("aoi_selection") or {}
        aois = selection.get("aois") or []
        if aois:
            args["aoi_ids"] = [format_aoi_ref(aoi) for aoi in aois]
    return args


def _text(result: Any) -> str:
    parts = getattr(result, "content", None) or []
    return "\n".join(
        part.text for part in parts if getattr(part, "type", None) == "text"
    )


def _structured(result: Any) -> dict:
    value = getattr(result, "structured_content", None)
    if value is None:
        value = getattr(result, "structuredContent", None)
    return dict(value or {})


def to_tool_message(
    result: Any, name: str, tool_call_id: Optional[str]
) -> ToolMessage:
    """One ``ToolMessage`` from an MCP result: the text for the model, the
    structured content as the artifact, the ``msg_type`` back on the
    response metadata (the frontend reads it there)."""
    if isinstance(result, ToolMessage):
        return result
    payload = _structured(result)
    msg_type = payload.pop("msg_type", None)
    # The MCP Apps view's copy of the result (rows of a pull, catalog text):
    # not for the frontend, and too large for the checkpoint.
    payload.pop("view", None)
    # The chart rows of a curated-only dataset come in _meta, out of reach
    # of an external host's model (src/zeno_mcp/results.py). The frontend
    # draws them.
    meta = getattr(result, "meta", None) or {}
    if CHART_ROWS_META in meta:
        payload["charts_data"] = meta[CHART_ROWS_META]
    is_error = bool(
        getattr(result, "is_error", None) or getattr(result, "isError", None)
    )
    return ToolMessage(
        content=_text(result),
        name=name,
        tool_call_id=tool_call_id or "",
        artifact=payload or None,
        status="error" if is_error else "success",
        response_metadata={"msg_type": msg_type} if msg_type else {},
    )


async def chain_interceptor(request: MCPToolCallRequest, handler):
    runtime = request.runtime
    state = dict(getattr(runtime, "state", None) or {})
    tool_call_id = getattr(runtime, "tool_call_id", None)
    result = await handler(
        request.override(
            headers=_headers(state),
            args=_args(request.name, dict(request.args), state),
        )
    )
    return to_tool_message(result, request.name, tool_call_id)


_tools: Optional[list[BaseTool]] = None


async def chain_tools() -> list[BaseTool]:
    """The four chain tools as LangChain tools that call the MCP server."""
    global _tools
    if _tools is None:
        # Deferred: the server imports the agent's tool cores.
        from src.zeno_mcp.server import mcp_server

        _tools = [
            convert_mcp_tool_to_langchain_tool(
                None,
                tool,
                connection=_connection(),  # type: ignore[arg-type]
                tool_interceptors=[chain_interceptor],
                server_name=SERVER_NAME,
            )
            for tool in await mcp_server.list_tools()
            if tool.name in CHAIN_TOOLS
        ]
    return _tools


async def with_chain_tools(tools: list[BaseTool]) -> list[BaseTool]:
    """``tools`` with each chain tool replaced by its MCP tool. Without a
    bearer token the server cannot know the caller: keep the local tools."""
    if not current_bearer():
        logger.info("chain_tools_local", reason="no bearer token")
        return tools
    remote = {tool.name: tool for tool in await chain_tools()}
    return [remote.get(tool.name, tool) for tool in tools]
