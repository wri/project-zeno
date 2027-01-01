"""Tests for the ``model`` that selects the agent model per request."""

import pytest
from langchain.agents.middleware import ModelFallbackMiddleware
from langgraph.checkpoint.memory import InMemorySaver

from src.agent import graph
from src.agent.agent_config import AgentConfig, AgentConfigRegistry
from src.agent.config import AgentSettings
from src.agent.llms import MODEL_REGISTRY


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


async def test_fetch_zeno_uses_the_selected_model(
    captured_agent_kwargs, registry
):
    await graph.fetch_zeno(
        ff="other",
        model="haiku",
        registry=registry,
        checkpointer=InMemorySaver(),
    )
    assert captured_agent_kwargs["model"] is MODEL_REGISTRY["haiku"]
    assert captured_agent_kwargs["system_prompt"] == "Other."


async def test_fetch_zeno_uses_the_default_model_without_a_model(
    captured_agent_kwargs, registry
):
    await graph.fetch_zeno(
        ff="other", registry=registry, checkpointer=InMemorySaver()
    )
    assert captured_agent_kwargs["model"] is graph.MODEL


async def test_fetch_zeno_drops_the_selected_model_from_the_fallbacks(
    captured_agent_kwargs, registry, monkeypatch
):
    monkeypatch.setattr(
        AgentSettings, "fallback_models", "gemini-flash,gemini-flash-lite"
    )
    await graph.fetch_zeno(
        model="gemini-flash",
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
    with pytest.raises(ValueError, match="Unknown model"):
        await graph.fetch_zeno(
            model="not-a-model",
            registry=registry,
            checkpointer=InMemorySaver(),
        )


async def test_fetch_zeno_accepts_an_openrouter_model(
    captured_agent_kwargs, registry, monkeypatch
):
    openrouter_model = object()
    monkeypatch.setitem(
        graph.MODEL_REGISTRY, "or:qwen4-35b-a3b", openrouter_model
    )
    await graph.fetch_zeno(
        model="or:qwen4-35b-a3b",
        registry=registry,
        checkpointer=InMemorySaver(),
    )
    assert captured_agent_kwargs["model"] is openrouter_model
