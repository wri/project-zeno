"""Tests for parsing ``ff`` and for the model that ``ff`` selects."""

import pytest
from langchain.agents.middleware import ModelFallbackMiddleware
from langgraph.checkpoint.memory import InMemorySaver

from src.agent import graph
from src.agent.agent_config import AgentConfig, AgentConfigRegistry
from src.agent.config import AgentSettings
from src.agent.feature_flags import FeatureFlagError, FeatureFlags, parse_ff
from src.agent.llms import MODEL_REGISTRY


@pytest.mark.parametrize(
    "ff, expected",
    [
        (None, FeatureFlags()),
        ("", FeatureFlags()),
        ("experimental", FeatureFlags(profile="experimental")),
        ("model-sonnet", FeatureFlags(model="sonnet")),
        (
            "lgms,model-gemini-flash",
            FeatureFlags(profile="lgms", model="gemini-flash"),
        ),
        (
            "model-haiku,experimental",
            FeatureFlags(profile="experimental", model="haiku"),
        ),
        (
            " experimental , ,model-gemini ",
            FeatureFlags("experimental", "gemini"),
        ),
    ],
)
def test_parse_ff(ff, expected):
    assert parse_ff(ff) == expected


def test_every_registered_model_can_be_selected():
    for name in MODEL_REGISTRY:
        assert parse_ff(f"model-{name}").model == name


@pytest.mark.parametrize(
    "ff",
    [
        "model-not-a-model",
        "model-",
        "model-sonnet,model-haiku",
        "experimental,lgms",
    ],
)
def test_parse_ff_rejects_invalid_values(ff):
    with pytest.raises(FeatureFlagError):
        parse_ff(ff)


@pytest.fixture
def captured_agent_kwargs(monkeypatch):
    """The keyword arguments fetch_zeno passes to create_agent."""
    captured = {}

    def fake_create_agent(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(graph, "create_agent", fake_create_agent)
    return captured


@pytest.fixture
def registry():
    registry = AgentConfigRegistry()
    registry.register(AgentConfig("default"))
    registry.register(AgentConfig("other", system_prompt="Other."))
    return registry


async def test_fetch_zeno_uses_the_model_named_by_ff(
    captured_agent_kwargs, registry
):
    await graph.fetch_zeno(
        ff="other,model-haiku",
        registry=registry,
        checkpointer=InMemorySaver(),
    )
    assert captured_agent_kwargs["model"] is MODEL_REGISTRY["haiku"]
    assert captured_agent_kwargs["system_prompt"] == "Other."


async def test_fetch_zeno_uses_the_default_model_without_a_model_flag(
    captured_agent_kwargs, registry
):
    await graph.fetch_zeno(
        ff="other", registry=registry, checkpointer=InMemorySaver()
    )
    assert captured_agent_kwargs["model"] is graph.MODEL


async def test_fetch_zeno_drops_the_chosen_model_from_the_fallbacks(
    captured_agent_kwargs, registry, monkeypatch
):
    monkeypatch.setattr(
        AgentSettings, "fallback_models", "gemini-flash,gemini-flash-lite"
    )
    await graph.fetch_zeno(
        ff="model-gemini-flash",
        registry=registry,
        checkpointer=InMemorySaver(),
    )
    fallback = next(
        m
        for m in captured_agent_kwargs["middleware"]
        if isinstance(m, ModelFallbackMiddleware)
    )
    assert fallback.models == [MODEL_REGISTRY["gemini-flash-lite"]]


async def test_fetch_zeno_rejects_an_unknown_model(registry):
    with pytest.raises(FeatureFlagError):
        await graph.fetch_zeno(
            ff="model-not-a-model",
            registry=registry,
            checkpointer=InMemorySaver(),
        )
