"""A fire alerts pull with no alerts gets a sentence, not an empty chart."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.agent.datasets.handlers.analytics_handler import (
    TREE_COVER_LOSS_ID,
    VIIRS_FIRE_ALERTS_ID,
)
from src.agent.subagents.analyst import tool as analyst_tool
from src.agent.subagents.analyst.tool import Analyst

NO_ALERTS = {"alert_date": [], "alert_confidence": [], "alert_count": []}
ONE_ALERT = {
    "alert_date": ["2026-12-24"],
    "alert_confidence": ["nominal"],
    "alert_count": [1],
}


class CustomChart(Exception):
    """Raised in place of the code executor path."""


def fire_pull(result, area="Luxembourg", dataset_id=VIIRS_FIRE_ALERTS_ID):
    return {
        "dataset_id": dataset_id,
        "dataset_name": "VIIRS fire alerts",
        "start_date": "2026-12-23",
        "end_date": "2026-12-29",
        "source_url": "https://analytics.example.com/result",
        "aoi_names": [area],
        "result": result,
    }


@pytest.fixture
def persist():
    async def load(statistics):
        if isinstance(statistics["result"], Exception):
            raise statistics["result"]
        return statistics["result"]

    persist = AsyncMock(return_value="insight-1")
    with (
        patch.object(analyst_tool, "_load_statistics_data", load),
        patch.object(analyst_tool, "persist_insight", persist),
        patch.object(analyst_tool, "current_user_id", return_value="user-1"),
        patch.object(
            Analyst, "_resolve_charts", AsyncMock(side_effect=CustomChart)
        ),
    ):
        yield persist


async def analyze(*pulls, chart="standard", language="en"):
    return await Analyst().analyze(
        "fire alerts",
        statistics=list(pulls),
        tool_call_id="call-1",
        language=language,
        chart=chart,
    )


@pytest.mark.parametrize("chart", ["standard", "custom"])
async def test_no_alerts_gives_a_sentence_and_no_chart(persist, chart):
    command = await analyze(fire_pull(NO_ALERTS), chart=chart)

    persist.assert_not_awaited()
    assert set(command.update) == {"messages"}
    (message,) = command.update["messages"]
    assert message.status == "success"
    assert (
        "Luxembourg: No fire alerts were detected from 2026-12-23 to "
        "2026-12-29." in message.content
    )


async def test_the_sentence_is_in_the_language_of_the_user(persist):
    command = await analyze(fire_pull(NO_ALERTS), language="es")

    assert (
        "No se detectaron alertas de incendios"
        in command.update["messages"][0].content
    )


async def test_a_period_with_alerts_keeps_its_chart(persist):
    command = await analyze(fire_pull(ONE_ALERT))

    assert len(command.update["charts_data"]) == 1


async def test_a_custom_chart_is_kept_when_another_pull_has_alerts(persist):
    with pytest.raises(CustomChart):
        await analyze(
            fire_pull(ONE_ALERT, area="Estonia"),
            fire_pull(NO_ALERTS),
            chart="custom",
        )


@pytest.mark.parametrize("result", [None, httpx.ConnectError("down")])
async def test_data_that_did_not_load_is_not_reported_as_no_alerts(
    persist, result
):
    with pytest.raises(CustomChart):
        await analyze(fire_pull(result))


async def test_other_datasets_are_unchanged(persist):
    with pytest.raises(CustomChart):
        await analyze(fire_pull(NO_ALERTS, dataset_id=TREE_COVER_LOSS_ID))
