"""The current selection comes from the messages' display payloads."""

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.agent.display_state import DISPLAY_KWARG, display_state

BRAZIL = {"name": "Brazil", "aois": [{"source": "gadm", "src_id": "BRA"}]}
PERU = {"name": "Peru", "aois": [{"source": "gadm", "src_id": "PER"}]}


def _tool(artifact, call_id="c"):
    return ToolMessage("ok", tool_call_id=call_id, artifact=artifact)


def test_the_latest_message_with_a_key_wins():
    state = {
        "messages": [
            _tool({"aoi_selection": BRAZIL}),
            AIMessage("..."),
            _tool({"aoi_selection": PERU}),
        ]
    }
    assert display_state(state)["aoi_selection"] == PERU


def test_a_ui_selection_on_a_human_message_counts_in_order():
    state = {
        "messages": [
            _tool({"aoi_selection": BRAZIL}),
            HumanMessage(
                "User selected AOI in UI: Peru",
                additional_kwargs={DISPLAY_KWARG: {"aoi_selection": PERU}},
            ),
        ]
    }
    assert display_state(state)["aoi_selection"] == PERU


def test_an_old_thread_keeps_its_state_keys():
    state = {"aoi_selection": BRAZIL, "messages": [AIMessage("hi")]}
    assert display_state(state)["aoi_selection"] == BRAZIL


def test_the_artifact_wins_over_the_state_key():
    state = {
        "aoi_selection": BRAZIL,
        "messages": [_tool({"aoi_selection": PERU})],
    }
    assert display_state(state)["aoi_selection"] == PERU


def test_pulls_add_up_and_a_repeated_id_counts_once():
    state = {
        "statistics": [{"id": "old"}],
        "messages": [
            _tool({"statistics": [{"id": "a"}]}),
            _tool({"statistics": [{"id": "b"}]}),
            _tool({"statistics": [{"id": "a"}]}),
        ],
    }
    ids = [s["id"] for s in display_state(state)["statistics"]]
    assert ids == ["old", "a", "b"]


def test_an_mcp_artifact_is_unwrapped():
    state = {
        "messages": [
            _tool({"structured_content": {"dataset": {"dataset_id": 4}}})
        ]
    }
    assert display_state(state)["dataset"] == {"dataset_id": 4}


def test_serialized_messages_of_a_trace_are_read():
    state = {
        "messages": [
            {
                "lc": 1,
                "type": "constructor",
                "kwargs": {"type": "tool", "artifact": {"insight_id": "i1"}},
            }
        ]
    }
    assert display_state(state)["insight_id"] == "i1"


def test_the_input_state_is_not_changed():
    state = {"messages": [_tool({"insight_id": "i1"})]}
    display_state(state)
    assert "insight_id" not in state
