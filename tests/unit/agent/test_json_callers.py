"""Callers that write user-visible text use resilient_json_output.

PZB-1243: measured on pick_dataset's selection LLM with Gemini Flash,
schema-constrained decoding corrupted or ran away on 10/100 replies, and JSON
by mime type with the schema in the prompt on 0/100. Each caller here goes
through its real prompt and a real ChatGoogleGenerativeAI.

pick_dataset picks with the decision model first and uses the selection LLM
only when a decision call fails, so its tests call the LLM path directly. The
decision model returns option keys, not text, so it is not affected.
"""

import pandas as pd
import pytest

from src.agent import llms
from src.agent.llms import json_output_instruction
from src.agent.subagents.analyst.charts.model import Insight, InsightChart
from src.agent.subagents.analyst.display_reviser import (
    InsightDisplayReviser,
    RevisedInsight,
)
from src.agent.subagents.pick_dataset import tool as pick_dataset
from src.agent.subagents.pick_dataset.schema import DatasetSelectionResponse
from tests.unit.agent.fake_gemini import (
    RequestSpyGemini,
    ScriptedGemini,
    StopBeforeNetwork,
)

QUERY = "Fale-me sobre o desmatamento no Pará, Brasil"


def _user_text(request: dict) -> str:
    return "".join(
        part.text for content in request["contents"] for part in content.parts
    )


def _assert_json_by_mime_type(request: dict, schema) -> None:
    config = request["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_schema is None
    assert config.response_json_schema is None
    assert _user_text(request).endswith(json_output_instruction(schema))


# --- pick_dataset -----------------------------------------------------------


@pytest.fixture
def candidates() -> pd.DataFrame:
    catalog = pick_dataset._catalog_by_id()
    return pd.DataFrame([catalog[4], catalog[11]])


@pytest.fixture
def small_model(monkeypatch):
    """The selection LLM uses the default small model: make it `model`."""

    def use(model):
        monkeypatch.setattr(llms, "SMALL_MODEL", model)
        monkeypatch.setattr(llms, "SMALL_FALLBACK_MODELS", [])
        return model

    return use


async def _select(candidates):
    """The selection LLM, the fallback when the decision model fails."""
    return await pick_dataset._select_with_llm(
        QUERY, candidates.copy(), removed_df=None, language="pt"
    )


@pytest.mark.asyncio
async def test_pick_dataset_asks_for_json_by_mime_type(
    candidates, small_model
):
    model = small_model(RequestSpyGemini.create())

    with pytest.raises(StopBeforeNetwork):
        await _select(candidates)

    (request,) = model.requests
    _assert_json_by_mime_type(request, DatasetSelectionResponse)


@pytest.mark.asyncio
async def test_pick_dataset_reply_round_trips_with_accents(
    candidates, small_model
):
    small_model(
        ScriptedGemini.create(
            '{"selected_dataset": {"dataset_id": 4,'
            ' "context_layer": "primary_forest",'
            ' "reason": "Melhor para o Pará."},'
            ' "suggested_datasets": null,'
            ' "reason": "Perda de cobertura arbórea no Pará."}'
        )
    )

    result = await _select(candidates)

    assert result.reason == "Perda de cobertura arbórea no Pará."
    assert result.selected_dataset.dataset_id == 4
    assert result.selected_dataset.reason == "Melhor para o Pará."


# --- display_reviser --------------------------------------------------------

INSIGHT = Insight(
    charts=[
        InsightChart(
            position=0,
            title="Perda anual no Pará",
            chart_type="bar",
            x_axis="year",
            y_axis="area_ha",
            chart_data=[{"year": 2020, "area_ha": 1234.5}],
        )
    ],
    primary_insight="O Pará perdeu 5% da cobertura.",
    follow_up_suggestions=["Comparar com o Maranhão"],
)


@pytest.mark.asyncio
async def test_display_reviser_asks_for_json_by_mime_type():
    model = RequestSpyGemini.create()

    with pytest.raises(StopBeforeNetwork):
        await InsightDisplayReviser(model).revise(INSIGHT, "Use um gráfico")

    (request,) = model.requests
    _assert_json_by_mime_type(request, RevisedInsight)


@pytest.mark.asyncio
async def test_display_reviser_reply_round_trips_with_accents():
    model = ScriptedGemini.create(
        '{"primary_insight": "O Pará perdeu 5% da cobertura arbórea.",'
        ' "follow_up_suggestions": ["Comparar com o Maranhão"],'
        ' "charts": [{"position": 0, "title": "Perda anual no Pará",'
        ' "chart_type": "line", "x_axis": "year", "y_axis": "area_ha"}]}'
    )

    result = await InsightDisplayReviser(model).revise(INSIGHT, "Use linhas")

    assert result.primary_insight == "O Pará perdeu 5% da cobertura arbórea."
    assert result.follow_up_suggestions == ["Comparar com o Maranhão"]
    assert result.charts[0].title == "Perda anual no Pará"
    assert result.charts[0].chart_type == "line"
