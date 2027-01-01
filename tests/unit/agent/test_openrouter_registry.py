"""OpenRouter backend registration in src.agent.llms.

The registry is built at import time, so these tests call the builder
directly and do not reload the module (importing llms has side effects).
"""

import pytest
from langchain_openai import ChatOpenAI

from src.agent.config import AgentSettings
from src.agent.llms import (
    DEFAULT_OPENROUTER_MODELS,
    build_openrouter_models,
    openrouter_slug,
    parse_openrouter_entry,
)

QWEN4 = "or:qwen4-35b-a3b"


@pytest.fixture
def api_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(AgentSettings, "openrouter_models", "")
    monkeypatch.setattr(
        AgentSettings, "openrouter_base_url", "https://openrouter.ai/api/v1"
    )
    monkeypatch.setattr(AgentSettings, "openrouter_max_tokens", 16_384)


@pytest.mark.parametrize(
    "model_id,expected",
    [
        ("qwen/qwen4-35b-a3b", QWEN4),
        ("deepseek/deepseek-v4.1-flash", "or:deepseek-v4.1-flash"),
        # No vendor prefix: the whole ID becomes the slug body.
        ("some-model", "or:some-model"),
    ],
)
def test_slug_drops_the_vendor_prefix(model_id, expected):
    assert openrouter_slug(model_id) == expected


def test_qwen4_is_a_default_model():
    assert "qwen/qwen4-35b-a3b" in DEFAULT_OPENROUTER_MODELS


def test_no_api_key_registers_nothing(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(AgentSettings, "openrouter_models", "")
    assert build_openrouter_models() == {}


def test_models_without_api_key_raise(monkeypatch):
    monkeypatch.setattr(
        AgentSettings, "openrouter_models", "deepseek/deepseek-v4.1-flash"
    )
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        build_openrouter_models()


def test_api_key_registers_the_default_models(api_key):
    models = build_openrouter_models()

    assert sorted(models) == [QWEN4]
    qwen = models[QWEN4]
    assert isinstance(qwen, ChatOpenAI)
    assert qwen.model_name == "qwen/qwen4-35b-a3b"
    assert str(qwen.openai_api_base) == "https://openrouter.ai/api/v1"
    assert qwen.max_tokens == 16_384
    assert qwen.temperature == 0
    assert qwen.extra_body == {"provider": {"require_parameters": True}}


def test_configured_models_are_added_to_the_defaults(api_key, monkeypatch):
    monkeypatch.setattr(
        AgentSettings,
        "openrouter_models",
        # A repeated default, a trailing comma and spaces are tolerated.
        " deepseek/deepseek-v4.1-flash , qwen/qwen4-35b-a3b ,",
    )

    models = build_openrouter_models()

    assert sorted(models) == ["or:deepseek-v4.1-flash", QWEN4]
    assert models["or:deepseek-v4.1-flash"].model_name == (
        "deepseek/deepseek-v4.1-flash"
    )


def test_base_url_is_configurable(api_key, monkeypatch):
    monkeypatch.setattr(
        AgentSettings, "openrouter_base_url", "https://proxy.example/v1"
    )
    model = build_openrouter_models()[QWEN4]
    assert str(model.openai_api_base) == "https://proxy.example/v1"


@pytest.mark.parametrize(
    "entry,model_id,providers",
    [
        ("vendor/model", "vendor/model", []),
        ("vendor/model@google-vertex", "vendor/model", ["google-vertex"]),
        (
            "vendor/model@google-vertex+parasail",
            "vendor/model",
            ["google-vertex", "parasail"],
        ),
        # Stray separators and spaces are tolerated.
        (" vendor/model @ parasail + ", "vendor/model", ["parasail"]),
    ],
)
def test_parse_entry_splits_model_from_providers(entry, model_id, providers):
    assert parse_openrouter_entry(entry) == (model_id, providers)


def test_pinned_slug_keeps_the_first_provider():
    """So a pinned and a default-routed variant can be compared."""
    assert openrouter_slug("meta-llama/llama-4-maverick") == (
        "or:llama-4-maverick"
    )
    assert (
        openrouter_slug(
            "meta-llama/llama-4-maverick", ["google-vertex", "parasail"]
        )
        == "or:llama-4-maverick@google-vertex"
    )


def test_pinning_sets_provider_routing(api_key, monkeypatch):
    monkeypatch.setattr(
        AgentSettings,
        "openrouter_models",
        "meta-llama/llama-4-maverick@google-vertex+parasail",
    )
    pinned = build_openrouter_models()["or:llama-4-maverick@google-vertex"]
    assert pinned.extra_body == {
        "provider": {
            "require_parameters": True,
            "only": ["google-vertex", "parasail"],
            "allow_fallbacks": True,
        }
    }


def test_effort_suffix_sets_reasoning_and_slug(api_key, monkeypatch):
    """One model can be registered with and without thinking."""
    monkeypatch.setattr(
        AgentSettings, "openrouter_models", "qwen/qwen4-35b-a3b#none"
    )
    models = build_openrouter_models()

    assert sorted(models) == [QWEN4, f"{QWEN4}#none"]
    assert models[f"{QWEN4}#none"].model_name == "qwen/qwen4-35b-a3b"
    assert models[f"{QWEN4}#none"].extra_body["reasoning"] == {
        "effort": "none"
    }
    assert "reasoning" not in models[QWEN4].extra_body
