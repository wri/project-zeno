"""The code executor interface: the factory, and what the Gemini executor sends.

``execute`` takes the DataFrames and prepares them itself. These tests pin the
request it sends, so the interface change does not change the Gemini request.
"""

import asyncio

import pandas as pd
import pytest

from src.agent.subagents.analyst.code_executors import (
    GeminiCodeExecutor,
    make_code_executor,
)
from src.agent.subagents.analyst.code_executors import gemini_executor as GE
from src.agent.subagents.analyst.code_executors.base import ExecutionResult


@pytest.fixture(autouse=True)
def no_client(monkeypatch):
    monkeypatch.setattr(GE.genai, "Client", lambda *a, **kw: object())


def _frames():
    return [
        (pd.DataFrame({"year": [2020, 2021], "value": [1.5, 2.0]}), "Loss A"),
        (pd.DataFrame({"name": ["x"], "area_ha": [3]}), "Loss B"),
    ]


def test_factory_returns_the_gemini_executor():
    assert isinstance(make_code_executor(), GeminiCodeExecutor)


def test_execute_sends_the_prompt_then_one_csv_part_for_each_frame(
    monkeypatch,
):
    sent = []
    parsed = ExecutionResult(parts=[], chart_data=[{"a": 1}], insight=None)

    async def fake_call(self, model, content_parts):
        sent.append((model, content_parts))
        return "response"

    monkeypatch.setattr(GeminiCodeExecutor, "_call_model", fake_call)
    monkeypatch.setattr(
        GeminiCodeExecutor, "_parse_response", lambda self, r: parsed
    )
    executor = GeminiCodeExecutor()

    result = asyncio.run(executor.execute("Analyze.", _frames()))

    assert result is parsed
    assert len(sent) == 1
    model, parts = sent[0]
    assert model == executor.model
    assert parts == [
        {"text": "Analyze."},
        {
            "inline_data": {
                "mime_type": "text/csv",
                "data": b"year,value\n2020,1.5\n2021,2.0\n",
            }
        },
        {
            "inline_data": {
                "mime_type": "text/csv",
                "data": b"name,area_ha\nx,3\n",
            }
        },
    ]


def test_execute_tries_the_fallbacks_then_returns_the_error(monkeypatch):
    tried = []

    async def failing_call(self, model, content_parts):
        tried.append(model)
        raise RuntimeError(f"{model} is down")

    monkeypatch.setattr(GeminiCodeExecutor, "_call_model", failing_call)
    executor = GeminiCodeExecutor()
    executor.model = "primary"
    executor.fallback_models = ["fallback"]

    result = asyncio.run(executor.execute("Analyze.", _frames()))

    assert tried == ["primary", "fallback"]
    assert result.error == "fallback is down"
    assert result.parts == []
    assert result.chart_data is None


def test_build_file_references_names_the_inputs_in_order():
    refs = GeminiCodeExecutor().build_file_references(_frames())

    assert refs == "- input_file_0.csv → Loss A\n- input_file_1.csv → Loss B"
