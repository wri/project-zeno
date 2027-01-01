import os
from typing import Any, Optional

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelFallbackMiddleware,
    ModelRetryMiddleware,
    wrap_tool_call,
)
from langchain.messages import ToolMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from src.agent.agent_config import (
    AgentConfig,
    AgentConfigRegistry,
    default_registry,
)
from src.agent.llms import (
    AVAILABLE_MODELS,
    FALLBACK_MODELS,
    MODEL,
    MODEL_REGISTRY,
    get_fallback_models,
)
from src.agent.middleware import (
    OneStateWriterMiddleware,
    SessionContextMiddleware,
)
from src.agent.prompts import INLINE_SKILLS, build_prompt
from src.agent.state import AgentState
from src.agent.tool_spec import set_bound_availability
from src.agent.tools.analytics_mcp.connection import analytics_mcp_server_tools
from src.agent.view_pages import prompt_section
from src.shared.config import SharedSettings
from src.shared.logging_config import get_logger

logger = get_logger(__name__)


def get_prompt(
    config: Optional[AgentConfig] = None, page: Optional[str] = None
) -> str:
    """Generate the system prompt from the config's tools and skills.

    The prompt is the numbered markdown sections in src/agent/prompts/,
    then the skills list and the current surface. ``page`` is the frontend
    surface the user is on (from ``view_context["page"]``, known at request
    time); registered pages (src/agent/view_pages.py) contribute a "Current
    surface" section with their scope and routing hints. Unknown/absent
    pages add nothing. The tool list is not in the prompt: each tool's
    schema description is its one description. The skills in
    INLINE_SKILLS are not listed: their workflow is in the sections.
    """
    if config is None:
        config = default_registry.resolve()
    available = config.availability()
    return build_prompt(
        available,
        [
            f"- {s.name}: {s.description}"
            for s in config.skill_metas()
            if s.name not in INLINE_SKILLS
        ],
        prompt_section(page, available),
    )


load_dotenv()


DATABASE_URL = os.environ["DATABASE_URL"].replace(
    "postgresql+asyncpg://", "postgresql://"
)

# Separate checkpointer connection pool
#
# NOTE: We maintain a separate psycopg pool for the checkpointer because:
# 1. AsyncPostgresSaver requires a psycopg AsyncConnectionPool (not SQLAlchemy)
# 2. Our global pool uses asyncpg driver (postgresql+asyncpg://) via SQLAlchemy
# 3. These are different PostgreSQL drivers and aren't directly compatible
# 4. Both pools connect to the same database but use different connection libraries
_checkpointer_pool: Optional[AsyncConnectionPool] = None


async def get_checkpointer_pool() -> AsyncConnectionPool:
    """Get or create the global checkpointer connection pool."""
    global _checkpointer_pool
    if _checkpointer_pool is None:
        _checkpointer_pool = AsyncConnectionPool(
            DATABASE_URL,
            min_size=SharedSettings.db_pool_size,
            max_size=SharedSettings.db_max_overflow
            + SharedSettings.db_pool_size,
            kwargs={
                "row_factory": dict_row,
                "autocommit": True,
                "prepare_threshold": 0,
            },
            open=False,  # Don't open automatically, we'll open it explicitly
        )
        await _checkpointer_pool.open()
    return _checkpointer_pool


async def close_checkpointer_pool():
    """Close the global checkpointer connection pool."""
    global _checkpointer_pool
    if _checkpointer_pool:
        await _checkpointer_pool.close()
        _checkpointer_pool = None


async def fetch_checkpointer() -> AsyncPostgresSaver:
    """Get an AsyncPostgresSaver using the checkpointer connection pool."""
    pool = await get_checkpointer_pool()
    checkpointer = AsyncPostgresSaver(pool)
    return checkpointer


# Tool args whose values identify the artifact a failed call was targeting;
# logged with the exception so an error can be tied to a specific record.
_TARGET_ID_ARGS = ("dashboard_id", "insight_id", "widget_id")


@wrap_tool_call
async def handle_tool_errors(request, handler):
    """Last-resort funnel for exceptions a tool did not anticipate.

    The raw exception stays server-side only: the returned ToolMessage is
    streamed to the model and on to the browser, so it must never carry
    driver/ORM text (SQL fragments, table names) — just the tool and the
    exception class.
    """
    try:
        return await handler(request)
    except Exception as e:
        tool_call = request.tool_call
        tool_name = tool_call.get("name") or "unknown"
        args = tool_call.get("args") or {}
        target_ids = {
            key: str(args[key]) for key in _TARGET_ID_ARGS if args.get(key)
        }
        logger.exception(
            "tool_execution_failed",
            tool_name=tool_name,
            tool_call_id=tool_call.get("id"),
            **target_ids,
        )
        return ToolMessage(
            content=(
                f"Tool '{tool_name}' failed unexpectedly "
                f"({type(e).__name__}). The error has been logged."
            ),
            tool_call_id=tool_call.get("id"),
            status="error",
        )


def _build_middleware(fallback_models):
    """Build the middleware stack: retry -> fallback -> tool error handling.

    Middleware execution order and interaction:
    1. ModelRetryMiddleware: Retries transient failures (rate limits, timeouts)
       - on_failure="error": Re-raises exception after exhausting retries
       - This allows the exception to propagate to ModelFallbackMiddleware

    2. ModelFallbackMiddleware: Tries alternative models on exceptions
       - Only triggers if an exception is raised (not on error messages)

    3. handle_tool_errors: Catches tool execution errors and returns ToolMessage
       - Final safety net for tool-specific failures

    4. SessionContextMiddleware: Prepends a live state snapshot before every
       model call (innermost, so it runs on every retry/fallback attempt)

    5. OneStateWriterMiddleware: keeps one state-writing tool call in each
       model step, so two tools never write the same state key in one step
    """
    middleware = [
        ModelRetryMiddleware(
            max_retries=3,
            backoff_factor=2.0,
            initial_delay=1.0,
            on_failure="error",  # Must be "error" to trigger fallback middleware
        ),
    ]
    if fallback_models:
        middleware.append(ModelFallbackMiddleware(*fallback_models))
    middleware.append(handle_tool_errors)
    middleware.append(SessionContextMiddleware())
    middleware.append(OneStateWriterMiddleware())
    return middleware


_CHECKPOINTER_UNSET = object()


async def fetch_zeno(
    ff: Optional[str] = None,
    registry: AgentConfigRegistry = default_registry,
    checkpointer: Any = _CHECKPOINTER_UNSET,
    config: Optional[AgentConfig] = None,
    page: Optional[str] = None,
    model: Optional[str] = None,
) -> CompiledStateGraph:
    """Setup the Zeno agent for the given config and feature flag.

    The config is resolved from ``ff`` via ``registry``; unknown flags fall
    back to the registry's default. Pass a custom ``registry`` in tests to
    inject isolated configs without mutating global state.

    ``page`` is the frontend surface for this request (from
    ``view_context["page"]``); it conditions the "# Current surface" prompt
    section. The agent is built per request, so a mid-thread page switch
    simply produces the matching prompt on the next request.

    ``model`` is a ``MODEL_REGISTRY`` key. When given, it replaces MODEL as
    the agent model for this request; the FALLBACK_MODELS stay, minus that
    model. An unknown name raises ``ValueError``.

    By default the Postgres checkpointer is used (API and durable CLI runs).
    Pass an explicit ``checkpointer`` (e.g. ``InMemorySaver()``) for local
    runs without Postgres, or ``None`` for a stateless single-turn agent.
    """
    if config is None:
        config = registry.resolve(ff)
    set_bound_availability(config.availability())
    logger.info("Agent profile set", profile=config.name)
    if model is None:
        agent_model = MODEL
        fallback_models = FALLBACK_MODELS
    elif model in MODEL_REGISTRY:
        agent_model = MODEL_REGISTRY[model]
        fallback_models = get_fallback_models(model)
        logger.info("Agent model set per request", model=model)
    else:
        raise ValueError(
            f"Unknown model: {model}. Available models: {AVAILABLE_MODELS}"
        )
    if checkpointer is _CHECKPOINTER_UNSET:
        checkpointer = await fetch_checkpointer()
    mcp_server_tools = await analytics_mcp_server_tools.named(
        config.mcp_server_tools
    )
    zeno_agent = create_agent(
        model=agent_model,
        tools=[*config.bound_tools(), *mcp_server_tools],
        state_schema=AgentState,
        system_prompt=config.system_prompt or get_prompt(config, page=page),
        middleware=_build_middleware(fallback_models),
        checkpointer=checkpointer,
    )
    return zeno_agent
