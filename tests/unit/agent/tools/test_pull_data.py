"""pull_data takes the AOIs and the dataset as ids, pulls, and writes what it
pulled to state, so the map tiles and the legend dates follow the analysis
(PZB-1563) and the map shows the areas of the pull."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agent.datasets.handlers.analytics_handler import INTEGRATED_ALERTS_ID
from src.agent.datasets.handlers.base import DataPullResult
from src.agent.selection_refs import SelectionRefError
from src.agent.tools import pull_data as pull_data_module
from src.agent.tools.pull_data import pull_data
from src.api.repositories import statistics_writer

BRAZIL = {
    "name": "Brazil",
    "subtype": "country",
    "source": "gadm",
    "src_id": "BRA",
}

# The dataset pick_dataset put in state on an earlier turn.
PICKED_ALERTS = {
    "dataset_id": INTEGRATED_ALERTS_ID,
    "dataset_name": "Integrated alerts",
    "context_layer": None,
    "selected_layer": None,
    "parameters": None,
    "start_date": "2023-12-01",
    "end_date": "2026-10-31",
    "tile_url": "https://tiles.example.com/alerts.png?start_date=2023-12-01",
    "layers": [],
    "context_layers": [],
    "reason": "",
}


@pytest.fixture(autouse=True)
def successful_pull(monkeypatch):
    class Orchestrator:
        async def pull_data(self, **kwargs):
            return DataPullResult(
                success=True,
                data={"aoi_id": ["BRA"], "name": ["Brazil"]},
                message="Pulled data.",
                analytics_api_url="https://analytics.example.com/result/1",
                canopy_cover=30,
            )

    async def resolve_aois(refs):
        if refs != ["gadm:BRA"]:
            raise SelectionRefError(f"Unknown AOI id(s): {', '.join(refs)}.")
        return [{**BRAZIL, "bbox": [-74.0, -34.0, -34.0, 5.0]}]

    session = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()

    @asynccontextmanager
    async def fake_pool_session():
        yield session

    monkeypatch.setattr(
        pull_data_module, "data_pull_orchestrator", Orchestrator()
    )
    monkeypatch.setattr(pull_data_module, "resolve_aois", resolve_aois)
    monkeypatch.setattr(
        statistics_writer, "get_session_from_pool", fake_pool_session
    )


async def _pull(
    start_date,
    end_date,
    aoi_ids=("gadm:BRA",),
    dataset_ref=str(INTEGRATED_ALERTS_ID),
):
    return await pull_data.coroutine(
        query="integrated alerts in Brazil",
        aoi_ids=list(aoi_ids),
        dataset_ref=dataset_ref,
        selection_name="Brazil",
        state={},
        start_date=start_date,
        end_date=end_date,
        tool_call_id="call-1",
    )


def _content(command):
    return command.update["messages"][0].content


async def test_new_date_range_moves_the_dataset_layer_to_it():
    command = await _pull("2025-03-01", "2025-03-31")

    dataset = command.update["dataset"]
    assert dataset["dataset_id"] == INTEGRATED_ALERTS_ID
    assert dataset["start_date"] == "2025-03-01"
    assert dataset["end_date"] == "2025-03-31"
    assert "2025-03-01" in dataset["tile_url"]
    assert command.update["statistics"][0]["start_date"] == "2025-03-01"


async def test_the_pull_writes_the_areas_it_pulled():
    command = await _pull("2025-03-01", "2025-03-31")

    selection = command.update["aoi_selection"]
    assert selection["name"] == "Brazil"
    assert [a["src_id"] for a in selection["aois"]] == ["BRA"]


async def test_the_message_gives_the_statistics_id():
    command = await _pull("2025-03-01", "2025-03-31")

    statistics_id = command.update["statistics"][0]["id"]
    assert statistics_id
    assert f"statistics_id: {statistics_id}" in _content(command)


async def test_the_statistics_in_state_carry_the_canopy_cover_the_pull_sent():
    command = await _pull("2025-03-01", "2025-03-31")

    assert command.update["statistics"][0]["canopy_cover"] == 30


async def test_an_unknown_aoi_id_is_feedback_and_pulls_nothing():
    command = await _pull("2025-03-01", "2025-03-31", aoi_ids=["gadm:XXX"])

    assert "gadm:XXX" in _content(command)
    assert "statistics" not in command.update


async def test_a_bad_dataset_ref_is_feedback_and_pulls_nothing():
    command = await _pull(
        "2025-03-01", "2025-03-31", dataset_ref="tree cover loss"
    )

    assert "does not start with a dataset id" in _content(command)
    assert "statistics" not in command.update
