"""The current selection, read from the messages of the thread.

The tools of the analysis chain run behind MCP and write no agent state.
Each tool result carries its display payload on the artifact of its
message: the AOI selection, the dataset, the pull, the insight. A selection
the user makes in the UI rides on the additional kwargs of its message
(``DISPLAY_KWARG``). So the current value of a key is its value in the
latest message that has it.

``display_state(state)`` returns the state with every display key replaced
by that value. Code that read ``state["aoi_selection"]`` and the other keys
reads ``display_state(state)`` instead. A thread from before the artifacts
has none, and keeps its state keys.

The messages can be LangChain message objects (the live state) or their
serialized dicts (a Langfuse trace output).
"""

from collections.abc import Mapping
from typing import Any, Optional

# The state keys a tool writes for the frontend to show (docs/selection-ids-
# plan.md, D5).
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

# The additional kwargs key of a human message that carries a UI selection.
DISPLAY_KWARG = "display"

# Keys whose values add up over the thread instead of replacing each other.
_CUMULATIVE = ("statistics", "cited_articles")


def _field(message: Any, name: str) -> Any:
    if isinstance(message, Mapping):
        if name in message:
            return message[name]
        kwargs = message.get("kwargs")
        if isinstance(kwargs, Mapping):
            return kwargs.get(name)
        return None
    return getattr(message, name, None)


def message_payload(message: Any) -> Optional[dict]:
    """The display payload a message carries, or None."""
    artifact = _field(message, "artifact")
    if isinstance(artifact, Mapping):
        wrapped = artifact.get("structured_content")
        payload = wrapped if isinstance(wrapped, Mapping) else artifact
        return dict(payload)
    extra = _field(message, "additional_kwargs")
    if isinstance(extra, Mapping) and isinstance(
        extra.get(DISPLAY_KWARG), Mapping
    ):
        return dict(extra[DISPLAY_KWARG])
    return None


def _merge(older: list, newer: list) -> list:
    """``older`` then ``newer``, an entry with an id once."""
    merged, seen = [], set()
    for entry in [*older, *newer]:
        key = entry.get("id") if isinstance(entry, Mapping) else None
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        merged.append(entry)
    return merged


def display_state(state: Optional[Mapping]) -> dict:
    """``state`` with each display key set to its latest value in the
    messages (see the module docstring)."""
    state = dict(state or {})
    latest: dict[str, Any] = {}
    collected: dict[str, list] = {key: [] for key in _CUMULATIVE}
    for message in state.get("messages") or []:
        payload = message_payload(message)
        if not payload:
            continue
        for key in DISPLAY_KEYS:
            if key not in payload:
                continue
            if key in _CUMULATIVE:
                collected[key].extend(payload[key] or [])
            else:
                latest[key] = payload[key]
    state.update(latest)
    for key, values in collected.items():
        if values:
            state[key] = _merge(list(state.get(key) or []), values)
    return state
