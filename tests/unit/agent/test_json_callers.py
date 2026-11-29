"""Callers that write user-visible text use resilient_json_output.

PZB-1243: measured on pick_dataset's selection LLM with Gemini Flash,
schema-constrained decoding corrupted or ran away on 10/100 replies, and JSON
by mime type with the schema in the prompt on 0/100. Each caller here goes
through its real prompt and a real ChatGoogleGenerativeAI.

pick_dataset picks with the decision model first and uses the selection LLM
only when a decision call fails, so its tests call the LLM path directly. The
decision model returns option keys, not text, so it is not affected.
"""

from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from src.agent import llms
from src.agent.llms import json_output_instruction
from src.agent.subagents.analyst.charts.model import Insight, InsightChart
from src.agent.subagents.analyst.display_reviser import (
    InsightDisplayReviser,
    RevisedInsight,
)
from src.agent.subagents.pick_aoi import tool as pick_aoi
from src.agent.subagents.pick_aoi.tool import Geocoder, PlaceQuery
from src.agent.subagents.pick_dataset import tool as pick_dataset
from src.agent.subagents.pick_dataset.schema import DatasetSelectionResponse
from src.api.routers.custom_areas import custom_area_name
from src.api.schemas import (
    CustomAreaNameRequest,
    CustomAreaNameResponse,
    ThreadNameOutput,
)
from src.api.services.analysis_templates.registry import get_template
from src.api.services.analysis_templates.text import (
    SectionText,
    generate_section_text,
)
from src.api.services.chat import generate_thread_name
from src.shared.decisions import DecisionError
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


# --- pick_aoi: place extraction --------------------------------------------
# The most sensitive caller: a corrupted place name means the area lookup
# fails, or finds the wrong place.


@pytest.mark.asyncio
async def test_place_extraction_asks_for_json_by_mime_type(small_model):
    model = small_model(RequestSpyGemini.create())

    with pytest.raises(StopBeforeNetwork):
        await Geocoder().extract(QUERY, None)

    (request,) = model.requests
    _assert_json_by_mime_type(request, PlaceQuery)


@pytest.mark.asyncio
async def test_place_extraction_reply_round_trips_with_accents(small_model):
    small_model(
        ScriptedGemini.create(
            '{"places": [{"place": "Pará", "canonical": "Pará",'
            ' "alternatives": ["Para"], "area_type": null}],'
            ' "subregion": null, "admin_term": null,'
            ' "named_concession": false}'
        )
    )

    result = await Geocoder().extract(QUERY, None)

    assert [p.place for p in result.places] == ["Pará"]
    assert result.places[0].canonical == "Pará"


# --- pick_aoi: AOI selection (the fallback when the decision model fails) ---

AOI_CANDIDATES = pd.DataFrame(
    [
        {
            "source": "gadm",
            "src_id": "BRA.14_1",
            "name": "Pará, Brasil",
            "subtype": "state-province",
        },
        {
            "source": "gadm",
            "src_id": "BRA.15_1",
            "name": "Paraíba, Brasil",
            "subtype": "state-province",
        },
    ]
)


@pytest.fixture
def decision_fails(monkeypatch):
    async def fail(*args, **kwargs):
        raise DecisionError("test: decision model unavailable")

    monkeypatch.setattr(pick_aoi, "_decide_aoi", fail)


@pytest.mark.asyncio
async def test_aoi_selection_asks_for_json_by_mime_type(
    small_model, decision_fails
):
    model = small_model(RequestSpyGemini.create())

    with pytest.raises(StopBeforeNetwork):
        await pick_aoi.select_best_aoi(QUERY, AOI_CANDIDATES)

    (request,) = model.requests
    _assert_json_by_mime_type(request, pick_aoi.AOIId)


@pytest.mark.asyncio
async def test_aoi_selection_reply_round_trips(small_model, decision_fails):
    small_model(ScriptedGemini.create('{"src_id": "BRA.14_1"}'))

    result = await pick_aoi.select_best_aoi(QUERY, AOI_CANDIDATES)

    assert (result.src_id, result.name) == ("BRA.14_1", "Pará, Brasil")


# --- Analysis template section text ----------------------------------------
# generate_section_text never raises: a failed call gives empty text and the
# fallback text is used, so these check the request, not an exception.


async def _section_text(model):
    return await generate_section_text(
        get_template("nrt-monitoring"),
        aoi_name="Pará",
        start_date="2026-09-09",
        end_date="2026-09-23",
        widget_summaries=["chart: Integrated alerts"],
        charts=[],
        language="pt",
        model=model,
    )


@pytest.mark.asyncio
async def test_section_text_asks_for_json_by_mime_type():
    model = RequestSpyGemini.create()

    await _section_text(model)

    (request,) = model.requests
    _assert_json_by_mime_type(request, SectionText)


@pytest.mark.asyncio
async def test_section_text_reply_round_trips_with_accents():
    model = ScriptedGemini.create(
        '{"title": "Alertas no Pará",'
        ' "description": "Os alertas no Pará caíram em setembro."}'
    )

    title, description = await _section_text(model)

    assert title == "Alertas no Pará"
    assert description == "Os alertas no Pará caíram em setembro."


# --- Thread naming ---------------------------------------------------------
# generate_thread_name never raises either: a failed call names the thread
# "Unnamed Thread".


@pytest.mark.asyncio
async def test_thread_naming_asks_for_json_by_mime_type(small_model):
    model = small_model(RequestSpyGemini.create())

    await generate_thread_name(QUERY)

    (request,) = model.requests
    _assert_json_by_mime_type(request, ThreadNameOutput)


@pytest.mark.asyncio
async def test_thread_naming_reply_round_trips_with_accents(small_model):
    small_model(ScriptedGemini.create('{"name": "Desmatamento no Pará"}'))

    assert await generate_thread_name(QUERY) == "Desmatamento no Pará"


# --- Custom area naming ----------------------------------------------------

FEATURES = CustomAreaNameRequest(
    features=[
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[-52, -3], [-51, -3], [-51, -2], [-52, -2], [-52, -3]]
                ],
            },
            "properties": {},
        }
    ]
)
USER = SimpleNamespace(id="user-1")


@pytest.mark.asyncio
async def test_custom_area_naming_asks_for_json_by_mime_type(small_model):
    model = small_model(RequestSpyGemini.create())

    with pytest.raises(HTTPException):
        await custom_area_name(FEATURES, USER)

    (request,) = model.requests
    _assert_json_by_mime_type(request, CustomAreaNameResponse)


@pytest.mark.asyncio
async def test_custom_area_naming_reply_round_trips_with_accents(
    small_model,
):
    small_model(ScriptedGemini.create('{"name": "Baixo Rio Xingú"}'))

    assert await custom_area_name(FEATURES, USER) == {
        "name": "Baixo Rio Xingú"
    }
