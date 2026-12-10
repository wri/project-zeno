"""Middleware for the Zeno agent.

SessionContextMiddleware prepends a live state snapshot to every model call
so the LLM always sees the current AOI, dataset, date range, pulled data and
active insight. It reads directly from request.state (the live LangGraph
AgentState, kept up to date by tool Command(update=...) returns).

This restores harness idea #2 ("current state auto-loads every turn").
"""

from datetime import date
from typing import Optional

from langchain.agents.middleware.types import AgentMiddleware, ModelRequest
from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.types import Command

from src.agent.datasets.curated_only import (
    CURATED_ONLY_SESSION_NOTE,
    is_curated_only,
)
from src.agent.language import DEFAULT_LANGUAGE, language_name
from src.agent.selection_refs import dataset_ref_or_none, format_aoi_ref
from src.agent.view_pages import get_page, on_screen_counts

# A subregion selection can hold up to 1000 areas. The session block is sent
# with every model call, so it lists the first ones only.
MAX_SESSION_AOI_IDS = 100


def format_session_block(state: dict) -> str:
    """Render a short text block summarizing the current session state.

    Reads the current AgentState (see src/agent/state.py): aoi_selection,
    dataset, start_date/end_date, statistics, insight_id.
    """
    today = date.today().isoformat()
    lines = [f"[Session — {today}]"]

    language = state.get("language") or DEFAULT_LANGUAGE
    lines.append(
        f"Language: {language_name(language)} ({language}) — write all "
        "user-facing text (replies, insights, chart titles) in this "
        "language"
    )

    aoi = state.get("aoi_selection") or {}
    name = aoi.get("name")
    aois = aoi.get("aois") or []
    if name:
        suffix = f" ({len(aois)} area(s))" if aois else ""
        lines.append(f"AOI: {name}{suffix}")
        if aois:
            refs = [format_aoi_ref(a) for a in aois[:MAX_SESSION_AOI_IDS]]
            more = len(aois) - len(refs)
            lines.append(
                "  aoi_ids: "
                + ", ".join(refs)
                + (
                    f" (and {more} more: see the pick_aoi result)"
                    if more
                    else ""
                )
            )
    else:
        lines.append("AOI: none")

    dataset = state.get("dataset") or {}
    ds_name = dataset.get("dataset_name")
    if ds_name:
        ctx = dataset.get("context_layer")
        line = f"Dataset: {ds_name}" + (f" (context: {ctx})" if ctx else "")
        # Which of a multi-layer dataset's layers is on the map. Carried on
        # every turn, not just the one it was picked, so the agent keeps
        # narrating the layer the user is actually looking at.
        layers = dataset.get("layers") or []
        if len(layers) > 1:
            selected = dataset.get("selected_layer")
            displayed = next(
                (lyr for lyr in layers if lyr.get("name") == selected),
                layers[0],
            )
            label = displayed.get("title") or displayed.get("name")
            if label:
                line += f" (map layer: {label}"
                if displayed.get("description"):
                    line += f" — {displayed['description']}"
                line += ")"
        if is_curated_only(dataset.get("dataset_id")):
            line += f" — {CURATED_ONLY_SESSION_NOTE}"
        lines.append(line)
        ref = dataset_ref_or_none(dataset)
        if ref:
            lines.append(f"  dataset_ref: {ref}")
    else:
        lines.append("Dataset: none")

    start = state.get("start_date")
    end = state.get("end_date")
    lines.append(
        f"Date range: {start} → {end}" if start or end else "Date range: none"
    )

    stats = state.get("statistics") or []
    if stats:
        labels = []
        # The latest pulls, with what each holds, so the model can pass the
        # right statistics_ids to generate_insights.
        for s in stats[-5:]:
            areas = ", ".join(s.get("aoi_names") or [])
            if len(areas) > 60:
                areas = areas[:57] + "..."
            labels.append(
                f"{s.get('id') or '?'} = {s.get('dataset_name') or '?'}, "
                f"{areas}, {s.get('start_date')} to {s.get('end_date')}"
            )
        lines.append(f"Pulled data: {len(stats)} (latest last)")
        lines.extend(f"  statistics_id {label}" for label in labels)
    else:
        lines.append("Pulled data: none")

    imagery = state.get("imagery") or {}
    if imagery:
        provider = imagery.get("provider") or "sentinel-2"
        line = f"Imagery: {provider} around {imagery.get('target_date')}"
        if imagery.get("window_days") is not None:
            line += (
                f" (±{imagery['window_days']} days, "
                f"<{imagery.get('max_cloud_cover')}% cloud)"
            )
        lines.append(line)
    else:
        lines.append("Imagery: none")

    insight_id = state.get("insight_id")
    lines.append(
        f"Active insight: {insight_id}"
        if insight_id
        else "Active insight: none"
    )

    lines.append(_view_breadcrumb(state.get("view_context")))

    return "\n".join(lines)


def _view_breadcrumb(view: dict | None) -> str:
    """One-line scope hint for the surface the user is on.

    Registered pages (src/agent/view_pages.py) render their own line with
    the page's scope semantics ("this dashboard" = ..., etc.); unregistered
    pages fall back to the generic count summary. Either way the bulky
    snapshot (exact viewport, full layer list) stays out of the prompt —
    the agent calls inspect_view_context when it actually needs it.
    """
    if not view:
        return "View: none"

    page_meta = get_page(view)
    if page_meta is not None:
        return page_meta.session_line(view)

    parts = []
    page = view.get("page")
    if page:
        parts.append(f"{page} page")
    parts.extend(on_screen_counts(view))

    summary = " · ".join(parts) if parts else "active"
    return f"View: {summary} (call inspect_view_context for details)"


class SessionContextMiddleware(AgentMiddleware):
    """Prepend a short session-context system message before every model
    call so the LLM always sees the current AOI, dataset, date range,
    pulled data and active insight.

    Reads from request.state which is the live LangGraph agent state,
    automatically updated by Command returns from tools.
    """

    async def awrap_model_call(self, request: ModelRequest, handler):
        state = request.state or {}
        block = format_session_block(state)
        request.messages = [
            SystemMessage(content=block),
            *request.messages,
        ]
        if request.runtime is not None:
            request.runtime.stream_writer(
                {
                    "type": "context",
                    "session_block": block,
                    "message_count": len(request.messages),
                }
            )
        return await handler(request)


# Tools that write no state key without a reducer. They can run in the same
# step as any other tool.
PARALLEL_SAFE_TOOLS = frozenset(
    {"read_skill", "inspect_view_context", "search_blogs"}
)


class OneStateWriterMiddleware(AgentMiddleware):
    """Keep at most one state-writing tool call in each model step.

    Most tools return a Command that writes state keys with no reducer
    (`nudge`, `dashboard_id`, `insight`, ...). When the model calls two of
    them in one step, LangGraph stops the run with
    INVALID_CONCURRENT_GRAPH_UPDATE (seen with `pick_aoi` and
    `pick_dataset`). The prompt already says to call tools one at a time;
    this makes it a guarantee. The calls in PARALLEL_SAFE_TOOLS are kept,
    and so is the first other call. The model sees the result and calls the
    dropped tools again in the next step if it still needs them. The first
    call of the step is always kept, so Gemini's thought signature (on the
    first function call) stays valid.
    """

    def after_model(self, state, runtime):
        messages = state.get("messages") or []
        if not messages:
            return None
        last = messages[-1]
        tool_calls = getattr(last, "tool_calls", None) or []
        if len(tool_calls) < 2:
            return None
        kept, writer_seen = [], False
        for call in tool_calls:
            if call["name"] in PARALLEL_SAFE_TOOLS:
                kept.append(call)
            elif not writer_seen:
                kept.append(call)
                writer_seen = True
        if len(kept) == len(tool_calls):
            return None
        return {"messages": [last.model_copy(update={"tool_calls": kept})]}


# The state keys a tool writes for the frontend to show (docs/selection-ids-
# plan.md, D5). The artifact of the tool's message carries the same values,
# so the frontend reads them from the tool result and not from state.
DISPLAY_KEYS = (
    "aoi_selection",
    "dataset",
    "nudge",
    "statistics",
    "start_date",
    "end_date",
    "insight_id",
    "insight",
    "charts_data",
    "codeact_parts",
    "follow_up_suggestions",
    "analysis_inputs",
    "imagery",
    "boundary_layer",
    "cited_articles",
    "dashboard_id",
)


def with_display_artifact(result, tool_call_id: Optional[str]):
    """Copy the display keys of a tool's state update onto the artifact of
    its own message.

    One copy for every tool, so the artifact and the state update cannot
    differ. The model never reads an artifact: LangChain sends only the
    message content to the model. A message that already has an artifact
    keeps it."""
    if not isinstance(result, Command) or not isinstance(result.update, dict):
        return result
    update = result.update
    payload = {key: update[key] for key in DISPLAY_KEYS if key in update}
    if not payload:
        return result
    messages = list(update.get("messages") or [])
    for index, message in enumerate(messages):
        if (
            isinstance(message, ToolMessage)
            and message.tool_call_id == tool_call_id
            and message.artifact is None
        ):
            messages[index] = message.model_copy(update={"artifact": payload})
            return Command(
                graph=result.graph,
                update={**update, "messages": messages},
                resume=result.resume,
                goto=result.goto,
            )
    return result


class DisplayArtifactMiddleware(AgentMiddleware):
    """Put each tool's display payload on its message (see
    ``with_display_artifact``)."""

    def wrap_tool_call(self, request, handler):
        return with_display_artifact(
            handler(request), request.tool_call.get("id")
        )

    async def awrap_tool_call(self, request, handler):
        return with_display_artifact(
            await handler(request), request.tool_call.get("id")
        )
