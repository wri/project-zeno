"""Turn a tool outcome into an MCP tool result.

The text content is the message for the model. The structured content is
the display payload: the same keys, in the same shape, as the agent state
keys the tool wrote before (see ``DISPLAY_KEYS``), plus the ids the model
copies into the next call. A client's model does not read the structured
content when the client keeps the two apart (``langchain-mcp-adapters`` puts
it on the message artifact).
"""

from typing import Any, Optional

from langchain_core.messages import ToolMessage
from langgraph.types import Command
from mcp.types import CallToolResult, TextContent

from src.agent.display_state import DISPLAY_KEYS


def tool_result(
    message: str,
    payload: Optional[dict[str, Any]] = None,
    *,
    msg_type: Optional[str] = None,
    is_error: bool = False,
) -> CallToolResult:
    structured = dict(payload or {})
    if msg_type:
        structured["msg_type"] = msg_type
    return CallToolResult(
        content=[TextContent(type="text", text=message)],
        structuredContent=structured or None,
        isError=is_error,
    )


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part if isinstance(part, str) else str(part.get("text", ""))
            for part in content
            if isinstance(part, (str, dict))
        )
    return str(content)


def command_result(
    command: Any, extra: Optional[dict[str, Any]] = None
) -> CallToolResult:
    """The MCP result of a tool core that returns a LangGraph ``Command``
    (the geocoder, the dataset selector, the analyst): its message as text,
    its display keys as structured content."""
    update = command.update if isinstance(command, Command) else {}
    update = update if isinstance(update, dict) else {}
    messages = [
        m for m in update.get("messages") or [] if isinstance(m, ToolMessage)
    ]
    message = messages[-1] if messages else None
    text = _text(message.content) if message is not None else ""
    payload = {key: update[key] for key in DISPLAY_KEYS if key in update}
    payload.update(extra or {})
    meta = (message.response_metadata or {}) if message is not None else {}
    return tool_result(
        text,
        payload,
        msg_type=meta.get("msg_type"),
        is_error=message is not None and message.status == "error",
    )


# The ``_meta`` key that carries the chart rows of a curated-only dataset.
CHART_ROWS_META = "zeno/charts_data"


def withhold_chart_rows(result: CallToolResult) -> CallToolResult:
    """Keep the chart rows of a curated-only dataset out of the structured
    content, where an external host's model could read them
    (``src/agent/datasets/curated_only.py``).

    The rows move to ``_meta``, which hosts do not give to the model. The
    agent puts them back on the artifact, for the frontend to draw
    (``src/agent/tools/chain_mcp.py``)."""
    structured = dict(result.structuredContent or {})
    charts = structured.get("charts_data")
    if not charts:
        return result
    structured["charts_data"] = [{**chart, "data": []} for chart in charts]
    meta = {**(result.meta or {}), CHART_ROWS_META: charts}
    return result.model_copy(
        update={"structuredContent": structured, "meta": meta}
    )
