"""Chat streaming and thread naming services."""

import json
import os
from typing import Any, Dict, Optional

from fastapi import HTTPException
from langchain_core.load import dumps
from langchain_core.messages import HumanMessage
from langfuse import Langfuse
from langfuse.langchain import CallbackHandler

from src.agent.agent_config import AgentConfigRegistry, default_registry
from src.agent.datasets.config import catalog_layers, resolve_selected_layer
from src.agent.datasets.tiles import to_dataset_layers
from src.agent.graph import fetch_zeno
from src.agent.language import resolve_language
from src.agent.llms import resilient_output
from src.api.schemas import ThreadNameOutput
from src.shared.geocoding_helpers import fetch_aoi_bbox
from src.shared.langfuse_tracing import auxiliary_config
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

# Deployments set GNW_STAGE (see the Helm values in project-zeno-deploy);
# STAGE stays supported for local use. Without both, traces from every
# environment carry the same "production" label.
os.environ["LANGFUSE_TRACING_ENVIRONMENT"] = (
    os.getenv("STAGE") or os.getenv("GNW_STAGE") or "production"
)

langfuse_client = Langfuse()


def pack(data) -> str:
    return json.dumps(data) + "\n"


async def replay_chat(thread_id):
    """
    Fetches an existing thread from Zeno checkpointer (persistent
    memory), and streams the content from each checkpoint, in a
    way that is as close as possible to how the /chat endpoint
    streams updates. Each checkpoint represents a transition from
    one node to the next in the graph's execution, so for each
    checkpoint we will track which elements have already been
    rendered, so as to only include new or updated elements in
    the stream response. Additional, each streamed update will
    contain a thread_id and a checkpoint_id.

    Args:
        thread_id (str): The ID of the thread to replay.
    Returns:
        AsyncGenerator[str, None]: A stream of updates for the specified
        thread. Each update includes the following keys:
            - node : the type of node (e.g. user, system)
            - timestamp : the time at which the update was created
            - update : the actual update content
            - checkpoint_id : the ID of the checkpoint
            - thread_id : the ID of the thread
    """
    config = {"configurable": {"thread_id": thread_id}}

    try:
        zeno_async = await fetch_zeno()

        checkpoints = [
            c async for c in zeno_async.aget_state_history(config=config)
        ]
        checkpoints = sorted(
            list(checkpoints), key=lambda x: x.metadata["step"]
        )
        checkpoints = [c for c in checkpoints if c.metadata["step"] >= 0]

        rendered_state_elements = {"messages": []}

        for checkpoint in checkpoints:
            update = {"messages": []}

            for message in checkpoint.values.get("messages", []):
                if (
                    message.id in rendered_state_elements["messages"]
                    or not message.content
                ):
                    continue
                rendered_state_elements["messages"].append(message.id)
                update["messages"].append(message)

            for key, value in checkpoint.values.items():
                if key == "messages":
                    continue

                if value in rendered_state_elements.setdefault(key, []):
                    continue
                rendered_state_elements[key].append(value)

                update[key] = value

            # The dedupe above drops analysis_inputs when an earlier insight
            # had the same inputs (or also none), but the frontend reads
            # them with each insight. So an update with an insight_id also
            # carries that checkpoint's inputs: null for a checkpoint saved
            # before the key existed. Every other key keeps the dedupe.
            if "insight_id" in update:
                update["analysis_inputs"] = checkpoint.values.get(
                    "analysis_inputs"
                )

            mtypes = set(m.type for m in update["messages"])

            node_type = (
                "agent"
                if mtypes == {"ai"} or len(mtypes) > 1
                else "tools"
                if mtypes == {"tool"}
                else "human"
            )

            update = {
                "node": node_type,
                "timestamp": checkpoint.created_at,
                "update": dumps(update),
                "checkpoint_id": checkpoint.config["configurable"][
                    "checkpoint_id"
                ],
                "thread_id": checkpoint.config["configurable"]["thread_id"],
            }

            yield pack(update)

    except Exception as e:
        logger.exception("Error during chat replay: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


def _with_catalog_layers(dataset: dict) -> dict:
    """Give a UI-selected dataset the catalog's layers (with their titles and
    descriptions) and validate its `selected_layer` the same way pick_dataset
    does, so both paths put the same layer shape into state."""
    dataset_id = dataset.get("dataset_id")
    raw_layers = catalog_layers(dataset_id)
    if not raw_layers:
        return dataset
    return {
        **dataset,
        "layers": [
            layer.model_dump() for layer in to_dataset_layers(raw_layers)
        ],
        "selected_layer": resolve_selected_layer(
            dataset_id, dataset.get("selected_layer")
        ),
    }


# State fields each ui_context slot writes. A slot sent as null clears them:
# the user removed that selection from the map.
_UI_SLOT_FIELDS = {
    "aoi_selected": ("aoi_selection",),
    "dataset_selected": ("dataset",),
    "daterange_selected": ("start_date", "end_date"),
}

_UI_SLOT_REMOVED = {
    "aoi_selected": "User removed the AOI in UI\n\n",
    "dataset_selected": "User removed the dataset in UI\n\n",
    "daterange_selected": "User removed the daterange in UI",
}


async def ui_context_updates(
    ui_context: dict,
) -> tuple[list[str], Dict[str, Any]]:
    """Turn ui_context slots into agent messages and state updates.

    A slot with a value overwrites the selection. A slot sent as null sets
    its state fields to None, which clears them: they are last-write
    channels. Returns the message lines and the state updates.
    """
    messages: list[str] = []
    state_updates: Dict[str, Any] = {}
    for action_type, action_data in ui_context.items():
        if action_data is None and action_type in _UI_SLOT_FIELDS:
            for field in _UI_SLOT_FIELDS[action_type]:
                state_updates[field] = None
            messages.append(_UI_SLOT_REMOVED[action_type])
            continue
        match action_type:
            case "aoi_selected":
                content = (
                    f"User selected AOI in UI: {action_data['aoi_name']}\n\n"
                )
                aoi = action_data["aoi"]
                if not aoi.get("bbox"):
                    aoi["bbox"] = await fetch_aoi_bbox(
                        aoi["source"], aoi["src_id"]
                    )
                state_updates["aoi_selection"] = {
                    "aois": [aoi],
                    "name": action_data["aoi_name"],
                }
            case "dataset_selected":
                content = f"User selected dataset in UI: {action_data['dataset']['dataset_name']}\n\n"
                state_updates["dataset"] = _with_catalog_layers(
                    action_data["dataset"]
                )
            case "daterange_selected":
                content = f"User selected daterange in UI: start_date: {action_data['start_date']}, end_date: {action_data['end_date']}"
                state_updates["start_date"] = action_data["start_date"]
                state_updates["end_date"] = action_data["end_date"]
            case _:
                content = f"User performed action in UI: {action_type}\n\n"
        messages.append(content)
    return messages, state_updates


async def stream_chat(
    query: str,
    user_persona: Optional[str] = None,
    ui_context: Optional[dict] = None,
    view_context: Optional[dict] = None,
    ui_action_only: Optional[bool] = False,
    thread_id: Optional[str] = None,
    langfuse_metadata: Optional[Dict] = {},
    user: Optional[dict] = None,
    ff: Optional[str] = None,
    model: Optional[str] = None,
    registry: AgentConfigRegistry = default_registry,
):
    langfuse_handler = CallbackHandler(update_trace=True)
    config = {
        "configurable": {"thread_id": thread_id},
        "callbacks": [langfuse_handler],
        "metadata": langfuse_metadata,
    }

    # The page the user is on conditions the "# Current surface" prompt
    # section; the rest of view_context stays ambient (see below).
    page = (view_context or {}).get("page")
    zeno_async = await fetch_zeno(
        ff=ff,
        model=model,
        registry=registry,
        page=page if isinstance(page, str) else None,
    )

    messages = []
    ui_action_message: list[str] = []
    state_updates: Dict[str, Any] = {}

    if ui_context:
        ui_action_message, ui_updates = await ui_context_updates(ui_context)
        state_updates.update(ui_updates)

    # Ambient view state is stored as-is for on-demand inspection — unlike
    # ui_context above, it does not become a message or merge into selections.
    if view_context:
        state_updates["view_context"] = view_context

    ui_action_content = "\n".join(ui_action_message).strip()
    if ui_action_content:
        messages.append(HumanMessage(content=ui_action_content))

    if not ui_action_only and query:
        messages.append(HumanMessage(content=query))
    else:
        messages.append(
            HumanMessage(
                content="User performed UI action only. Acknowledge the updates and ask what they would like to do next with their selections."
            )
        )

    state_updates["messages"] = messages
    state_updates["user_persona"] = user_persona

    # Omitted (rather than defaulted) when there's no new signal, so the
    # thread's last-known language (AgentState.language) carries over.
    # Detection only runs once per conversation (see resolve_language) — an
    # extra checkpoint read here is cheaper than an extra LLM call every turn.
    existing_state = await zeno_async.aget_state(config=config)
    language = await resolve_language(
        preferred_language_code=(user or {}).get("preferred_language_code"),
        query=query,
        already_resolved=bool(existing_state.values.get("language")),
        # Runs before astream, so there is no ambient handler to inherit and
        # the call would otherwise be billed untraced. It joins the request's
        # trace (the turn) when a request span is active.
        config=auxiliary_config(
            "detect_language",
            session_id=thread_id,
            in_turn_request=True,
            # The caller's user dict carries profile fields, not the id; the
            # id is already resolved into langfuse_metadata for the graph.
            user_id=(langfuse_metadata or {}).get("langfuse_user_id"),
        ),
    )
    if language:
        state_updates["language"] = language

    try:
        stream = zeno_async.astream(
            state_updates,
            config=config,
            stream_mode="updates",
            subgraphs=False,
        )

        async for update in stream:
            try:
                node = next(iter(update.keys()))

                yield pack(
                    {
                        "node": node,
                        "update": dumps(update[node]),
                    }
                )
            except Exception as e:
                logger.exception(
                    "Error processing stream update",
                    error=str(e),
                    update=update,
                )
                yield pack(
                    {
                        "node": "error",
                        "update": dumps(
                            {
                                "error": True,
                                "message": str(e),
                                "error_type": type(e).__name__,
                                "type": "stream_processing_error",
                            }
                        ),
                    }
                )
                continue

        trace_id = getattr(langfuse_handler, "last_trace_id", None)
        if trace_id:
            try:
                trace_url = langfuse_client.get_trace_url(trace_id=trace_id)
            except (AttributeError, Exception):
                logger.warning(
                    "Failed to get trace URL from Langfuse client",
                    trace_id=trace_id,
                )
                trace_url = None

            yield pack(
                {
                    "node": "trace_info",
                    "update": dumps(
                        {"trace_id": trace_id, "trace_url": trace_url}
                    ),
                }
            )

    except Exception as e:
        logger.exception("Error during chat streaming: %s", e)
        yield pack(
            {
                "node": "error",
                "update": dumps(
                    {
                        "error": True,
                        "message": str(e),
                        "error_type": type(e).__name__,
                        "type": "stream_initialization_error",
                        "fatal": True,
                    }
                ),
            }
        )


async def generate_thread_name(
    query: str,
    thread_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> str:
    """
    Generate a descriptive name for a chat thread based on the user's query.

    Traced with ``auxiliary_config``: this runs in the /chat request but outside
    the graph invocation, so it has no ambient callback handler of its own.
    """
    try:
        prompt = f"""Generate a concise, descriptive title (max 50 chars) for a chat conversation that starts with this query:

        QUERY:
        {query}

        RULES:
        - Never include any dates in the name, the user might ask for a date range that is not available.
        - Never write "intact forest loss". Tree cover loss inside intact forest landscapes is a different
          measurement from the reduction in intact forest extent, and that wording conflates the two. Use
          "tree cover loss in intact forest" instead.
        """
        response = await resilient_output(ThreadNameOutput).ainvoke(
            prompt,
            config=auxiliary_config(
                "generate_thread_name",
                session_id=thread_id,
                user_id=user_id,
                in_turn_request=True,
            ),
        )
        name = response.name
        if len(name) > 50:
            return name[:47] + "..."
        return name
    except Exception as e:
        logger.exception("Error generating thread name: %s", e)
        return "Unnamed Thread"
