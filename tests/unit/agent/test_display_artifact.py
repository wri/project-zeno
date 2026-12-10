"""Each tool's display payload rides on its own message's artifact."""

from langchain_core.messages import ToolMessage
from langgraph.types import Command

from src.agent.middleware import (
    DisplayArtifactMiddleware,
    with_display_artifact,
)


def _command(**update):
    return Command(
        update={
            **update,
            "messages": [ToolMessage("done", tool_call_id="call-1")],
        }
    )


def test_the_display_keys_of_the_update_go_on_the_artifact():
    aoi_selection = {"name": "Brazil", "aois": [{"src_id": "BRA"}]}
    result = with_display_artifact(
        _command(aoi_selection=aoi_selection, language="en"), "call-1"
    )

    message = result.update["messages"][0]
    assert message.artifact == {"aoi_selection": aoi_selection}
    # The state update itself is unchanged.
    assert result.update["aoi_selection"] == aoi_selection
    assert result.update["language"] == "en"


def test_an_update_with_no_display_key_is_left_alone():
    command = _command(language="en")
    assert with_display_artifact(command, "call-1") is command


def test_only_the_tools_own_message_gets_the_artifact():
    command = Command(
        update={
            "dataset": {"dataset_id": 4},
            "messages": [ToolMessage("other", tool_call_id="call-2")],
        }
    )
    assert with_display_artifact(command, "call-1") is command


def test_a_message_with_an_artifact_keeps_it():
    command = Command(
        update={
            "dataset": {"dataset_id": 4},
            "messages": [
                ToolMessage("done", tool_call_id="call-1", artifact={"x": 1})
            ],
        }
    )
    assert with_display_artifact(command, "call-1") is command


def test_a_plain_tool_message_is_left_alone():
    message = ToolMessage("done", tool_call_id="call-1")
    assert with_display_artifact(message, "call-1") is message


async def test_the_middleware_wraps_async_tool_calls():
    class Request:
        tool_call = {"id": "call-1"}

    async def handler(request):
        return _command(insight_id="i1", charts_data=[{"id": "c"}])

    result = await DisplayArtifactMiddleware().awrap_tool_call(
        Request(), handler
    )
    assert result.update["messages"][0].artifact == {
        "insight_id": "i1",
        "charts_data": [{"id": "c"}],
    }
