"""resilient_json_output adds the JSON instruction to the request itself.

PZB-1243: with no response schema sent, the prompt is the model's only guide
to the reply's shape. Adding the instruction in one place means no caller can
forget it. Flat schemas get the key list (json_reply_instruction); nested ones
get the JSON Schema itself, the form measured with pick_dataset (0/100
corrupted, against 10/100 with schema-constrained decoding).
"""

import json

import pytest
from pydantic import BaseModel

from src.agent import llms
from src.agent.llms import json_output_instruction, json_reply_instruction
from tests.unit.agent.fake_gemini import RequestSpyGemini, StopBeforeNetwork
from tests.unit.agent.test_llms import _ScriptedModel


class _Pick(BaseModel):
    choice: str


class _Place(BaseModel):
    name: str


class _Places(BaseModel):
    places: list[_Place]


# --- Which instruction a schema gets ---------------------------------------


def test_a_flat_schema_gets_the_key_list():
    assert json_output_instruction(_Pick) == json_reply_instruction(_Pick)


def test_a_nested_schema_gets_the_json_schema():
    assert json_output_instruction(_Places) == (
        "Reply with a single JSON object and nothing else, matching this "
        "JSON Schema. Do not wrap it in code fences.\n"
        + json.dumps(_Places.model_json_schema(), ensure_ascii=False)
    )


# --- Where it goes ----------------------------------------------------------


def _user_text(request: dict) -> str:
    return "".join(
        part.text for content in request["contents"] for part in content.parts
    )


async def _captured_request(schema) -> dict:
    model = RequestSpyGemini.create()
    with pytest.raises(StopBeforeNetwork):
        await llms.resilient_json_output(schema, model).ainvoke("Pará?")
    (request,) = model.requests
    return request


@pytest.mark.parametrize("schema", [_Pick, _Places], ids=["flat", "nested"])
@pytest.mark.asyncio
async def test_the_instruction_follows_the_callers_message(schema):
    request = await _captured_request(schema)

    assert _user_text(request) == (
        "Pará?\n\n" + json_output_instruction(schema)
    )


@pytest.mark.asyncio
async def test_a_non_gemini_model_keeps_structured_output():
    model = _ScriptedModel("Paraná")

    result = await llms.resilient_json_output(_Pick, model).ainvoke("q")

    assert result == _Pick(choice="Paraná")
    assert model.calls == 1
