import json
import os
import re
import types
import typing
from typing import Optional

from dotenv import load_dotenv
from google.genai.errors import ServerError
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, convert_to_messages
from langchain_core.prompt_values import PromptValue
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, SecretStr, ValidationError

from src.agent.config import AgentSettings
from src.shared.logging_config import get_logger
from src.shared.text_sanitize import strip_control_chars_deep

load_dotenv()

logger = get_logger(__name__)


# Anthropic
SONNET = ChatAnthropic(
    model="claude-sonnet-4-6",
    temperature=0,
    max_tokens=64_000,  # Sonnet has a limit of max 64000 tokens
)
HAIKU = ChatAnthropic(
    model="claude-haiku-4-5",
    temperature=0,
    max_tokens=8_192,  # Haiku has a limit of max 8192 tokens
)

# Google
GEMINI = ChatGoogleGenerativeAI(
    model="gemini-3.1-pro-preview",
    max_tokens=None,  # max_tokens=None means no limit
    include_thoughts=False,
    thinking_level="low",
    max_retries=AgentSettings.llm_max_retries,
    timeout=300,
)
GEMINI_FLASH = ChatGoogleGenerativeAI(
    model="gemini-3-flash-preview",
    max_tokens=None,  # max_tokens=None means no limit
    include_thoughts=False,
    max_retries=AgentSettings.llm_max_retries,
    thinking_level="low",
    timeout=300,
)
GEMINI_FLASH_LITE = ChatGoogleGenerativeAI(
    model="gemini-3.5-flash-lite",
    max_tokens=None,  # max_tokens=None means no limit
    include_thoughts=False,
    max_retries=AgentSettings.llm_max_retries,
    thinking_level="low",
    timeout=300,
)
# Single-shot classification (e.g. language detection in src.agent.language):
# minimal thinking cuts latency roughly in half vs. GEMINI_FLASH_LITE's "low"
# for tasks that need no reasoning at all, just a short constrained answer.
GEMINI_FLASH_LITE_MINIMAL = ChatGoogleGenerativeAI(
    model="gemini-3.5-flash-lite",
    max_tokens=20,
    include_thoughts=False,
    max_retries=AgentSettings.llm_max_retries,
    thinking_level="minimal",
    timeout=30,
)
# OpenAI
# GPT = ChatOpenAI(
#     model="gpt-4o",
#     temperature=0,
#     max_tokens=None,  # max_tokens=None means no limit
# )

# OpenRouter
OPENROUTER_SLUG_PREFIX = "or:"

# OpenRouter models that we benchmarked. They are registered when
# OPENROUTER_API_KEY is set. OPENROUTER_MODELS adds more.
# - qwen/qwen4-35b-a3b (2026-12-10): North Star 80.3% on the full
#   BENCHMARK, against 80.7% for DeepSeek V4.1 Flash and 81.4% for Gemini
#   Flash, at about $0.0014 for each question (PR #921).
DEFAULT_OPENROUTER_MODELS = ("qwen/qwen4-35b-a3b",)


def parse_openrouter_entry(entry: str) -> tuple[str, list[str]]:
    """Split an OpenRouter model entry into its model ID and provider pins.

    ``vendor/model`` -> ("vendor/model", []) and lets OpenRouter route.
    ``vendor/model@google-vertex+parasail`` pins the request to those
    providers, in that order.

    Pinning matters because OpenRouter routes one model across several
    providers whose capabilities differ. Some providers do not support tool
    calling, so a default-routed request can go to a provider that cannot
    run the agent.
    """
    model_id, _, providers = entry.partition("@")
    pins = [p.strip() for p in providers.split("+") if p.strip()]
    return model_id.strip(), pins


def openrouter_slug(model_id: str, providers: list[str] | None = None) -> str:
    """Registry slug for an OpenRouter model ID.

    ``qwen/qwen4-35b-a3b`` -> ``or:qwen4-35b-a3b``. Slugs address the
    registry (MODEL, SMALL_MODEL, FALLBACK_MODELS, the chat ``model``
    field); the full IDs go to OpenRouter. The prefix keeps these apart from
    the models above.

    A pinned entry keeps its first provider in the slug
    (``or:llama-4-maverick@google-vertex``), so a pinned and a default-routed
    variant of one model can both be registered and compared.
    """
    slug = OPENROUTER_SLUG_PREFIX + model_id.split("/", 1)[-1]
    return f"{slug}@{providers[0]}" if providers else slug


def _openrouter_entries() -> list[str]:
    configured = [
        part.strip()
        for part in AgentSettings.openrouter_models.split(",")
        if part.strip()
    ]
    if not os.environ.get("OPENROUTER_API_KEY"):
        if configured:
            # Fail at start, not with a confusing 401 on the first turn.
            raise ValueError(
                "OPENROUTER_MODELS is set but OPENROUTER_API_KEY is not"
            )
        return []
    return list(dict.fromkeys([*DEFAULT_OPENROUTER_MODELS, *configured]))


def build_openrouter_models() -> dict[str, BaseChatModel]:
    """One ChatOpenAI for each OpenRouter model, keyed by slug.

    The models are DEFAULT_OPENROUTER_MODELS and the ones in
    OPENROUTER_MODELS. Without OPENROUTER_API_KEY, no OpenRouter model is
    registered; with OPENROUTER_MODELS set and no key, this raises.
    OpenRouter serves an OpenAI-compatible API, so ChatOpenAI needs only a
    base URL.
    """
    models: dict[str, BaseChatModel] = {}
    for entry in _openrouter_entries():
        # "#<effort>" sets the reasoning effort (for example "#none" turns
        # thinking off). The slug keeps the suffix, so one model can be
        # registered with and without thinking.
        entry, _, effort = entry.partition("#")
        effort = effort.strip()
        model_id, providers = parse_openrouter_entry(entry)
        if not model_id:
            continue
        # require_parameters: route only to providers that support every
        # parameter of the request (tools, structured output). Without it a
        # request can go to a provider with no tool calling, which looks
        # like a model failure.
        extra_body: dict = {"provider": {"require_parameters": True}}
        if providers:
            # allow_fallbacks stays on, but "only" limits the candidates, so
            # a fallback never goes to a provider outside the pinned set.
            extra_body["provider"].update(
                {"only": providers, "allow_fallbacks": True}
            )
        slug = openrouter_slug(model_id, providers)
        if effort:
            extra_body["reasoning"] = {"effort": effort}
            slug = f"{slug}#{effort}"
        models[slug] = ChatOpenAI(
            model=model_id,
            base_url=AgentSettings.openrouter_base_url,
            api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
            temperature=0,
            max_tokens=AgentSettings.openrouter_max_tokens,
            max_retries=AgentSettings.llm_max_retries,
            timeout=300,
            # Attribution headers: they name the app in the OpenRouter
            # dashboard and have no other effect.
            default_headers={
                "HTTP-Referer": "https://github.com/wri/project-zeno",
                "X-Title": "project-zeno",
            },
            extra_body=extra_body,
        )
    return models


# Model Registry for dynamic selection
MODEL_REGISTRY: dict[str, BaseChatModel] = {
    "sonnet": SONNET,
    "haiku": HAIKU,
    "gemini": GEMINI,
    "gemini-flash": GEMINI_FLASH,
    "gemini-flash-lite": GEMINI_FLASH_LITE,
    # "gpt": GPT,
    **build_openrouter_models(),
}

# Available models list for frontend
AVAILABLE_MODELS = list(MODEL_REGISTRY.keys())


def get_model():
    """Get the configured model from environment or default to sonnet."""
    model_name = AgentSettings.model.lower()
    if model_name not in MODEL_REGISTRY:
        raise ValueError(
            f"Unknown model: {model_name}. Available models: {AVAILABLE_MODELS}"
        )
    return MODEL_REGISTRY[model_name]


def get_small_model():
    """Get the configured small model from environment or default to haiku."""
    model_name = AgentSettings.small_model.lower()
    if model_name not in MODEL_REGISTRY:
        raise ValueError(
            f"Unknown small model: {model_name}. Available models: {AVAILABLE_MODELS}"
        )
    return MODEL_REGISTRY[model_name]


def _fallbacks_for(primary: str, raw: str):
    """The registry models named in comma-separated `raw`, minus `primary`.

    Raises ValueError if any model name is unknown.
    """
    models = []
    for name in raw.split(","):
        name = name.strip().lower()
        if not name or name == primary.lower():
            continue
        if name not in MODEL_REGISTRY:
            raise ValueError(
                f"Unknown fallback model: {name}. Available models: {AVAILABLE_MODELS}"
            )
        models.append(MODEL_REGISTRY[name])
    return models


def get_fallback_models(primary: Optional[str] = None):
    """Get the configured fallback models from environment.

    Returns a list of BaseChatModel instances, filtering out the primary
    model: ``primary`` when given (a model chosen per request with ``ff``),
    else MODEL. Returns empty list if FALLBACK_MODELS is empty.
    Raises ValueError if any model name is unknown.
    """
    return _fallbacks_for(
        primary or AgentSettings.model, AgentSettings.fallback_models
    )


def get_small_fallback_models():
    """The models SMALL_MODEL calls fall back to, from SMALL_FALLBACK_MODELS,
    filtering out the small model itself."""
    return _fallbacks_for(
        AgentSettings.small_model, AgentSettings.small_fallback_models
    )


# Base Model - dynamically selected from environment
MODEL = get_model()

# Small Model - dynamically selected from environment
SMALL_MODEL = get_small_model()

# Fallback models for resilience
FALLBACK_MODELS = get_fallback_models()

SMALL_FALLBACK_MODELS = get_small_fallback_models()

# Retry policy for model calls made outside the agent loop. Gemini answers
# 5xx (most often 503 UNAVAILABLE, "high demand") when it is briefly
# overloaded, and a retry a second or two later usually goes through. Other
# errors are not retried: a 400 fails the same way twice, and a 429 is better
# served by another model's quota than by waiting on this one's.
TRANSIENT_ERRORS = (ServerError,)
RETRY_ATTEMPTS = 3
RETRY_WAIT = {"initial": 1.0, "max": 4.0, "exp_base": 2.0}


def _strip_control_chars_from(schema: type[BaseModel]) -> Runnable:
    """Strip control characters from every string in a structured reply.

    Gemini Flash sometimes puts a control character where an accented letter
    belongs (PZB-1243).
    """

    def _strip(reply: BaseModel) -> BaseModel:
        return _strip_and_validate(schema, reply)

    return RunnableLambda(_strip)


def _strip_and_validate(schema: type[BaseModel], reply: BaseModel):
    """`reply` with control characters stripped, validated again."""
    return schema.model_validate(
        strip_control_chars_deep(reply.model_dump(), field=schema.__name__)
    )


_JSON_KINDS = {
    str: "a string",
    int: "an integer",
    float: "a number",
    bool: "a boolean",
}
_JSON_ARRAY_ITEMS = {
    str: "strings",
    int: "integers",
    float: "numbers",
    bool: "booleans",
}


_UNIONS = (typing.Union, types.UnionType)


def json_reply_instruction(schema: type[BaseModel]) -> str:
    """The prompt line asking for a JSON reply with `schema`'s keys.

    Only flat schemas are supported: str, int, float and bool fields, and
    lists of them. Anything else raises TypeError, naming the field.
    """
    keys = [
        f'"{name}" ({_describe(name, field.annotation)})'
        for name, field in schema.model_fields.items()
    ]
    if len(keys) == 1:
        listed = f"this key: {keys[0]}"
    else:
        listed = f"these keys: {', '.join(keys[:-1])} and {keys[-1]}"
    return (
        "Reply with a single JSON object and nothing else, with exactly "
        f"{listed}. Do not wrap it in code fences."
    )


def _describe(name: str, annotation) -> str:
    """How the instruction describes one field's type."""
    if annotation in _JSON_KINDS:
        return _JSON_KINDS[annotation]
    if typing.get_origin(annotation) is list:
        (item,) = typing.get_args(annotation) or (None,)
        if item in _JSON_ARRAY_ITEMS:
            return f"an array of {_JSON_ARRAY_ITEMS[item]}"
    raise TypeError(
        f'Field "{name}" has type {_type_name(annotation)}, which '
        "json_reply_instruction cannot describe. Supported types are "
        f"{', '.join(_type_name(k) for k in _JSON_KINDS)}, and lists of them."
    )


def _type_name(annotation) -> str:
    """A short, readable name for a type: `_Place`, `list[_Place]`.

    Unions (note Optionals are Union[<type>, NoneType]) are written out as
    `<type> | <type>`, because Python names them differently depending
    on the version and on how they were written.
    """
    if annotation is type(None):
        return "None"
    origin = typing.get_origin(annotation)
    if origin is None:
        return getattr(annotation, "__qualname__", repr(annotation))
    args = [_type_name(a) for a in typing.get_args(annotation)]
    if origin in _UNIONS:
        return " | ".join(args)
    return f"{_type_name(origin)}[{', '.join(args)}]"


def _with_retries_and_fallbacks(
    schema: type[BaseModel],
    model: Optional[BaseChatModel],
    build: typing.Callable[[BaseChatModel], Runnable],
) -> Runnable:
    """Retries, fallbacks and control-character stripping around `build`.

    `build(m)` turns one model into a pipeline that returns a `schema`
    instance. Each is retried on TRANSIENT_ERRORS; when one still fails, for
    any reason, the next model is tried. The reply is cleaned once at the
    end, whichever model produced it.
    """
    models = (
        [model] if model is not None else [SMALL_MODEL, *SMALL_FALLBACK_MODELS]
    )
    primary, *fallbacks = [
        build(m).with_retry(
            retry_if_exception_type=TRANSIENT_ERRORS,
            exponential_jitter_params=RETRY_WAIT,
            stop_after_attempt=RETRY_ATTEMPTS,
        )
        for m in models
    ]
    chain = primary.with_fallbacks(fallbacks) if fallbacks else primary
    return chain | _strip_control_chars_from(schema)


# Responses are sometimes encapsulated in code fences even though we request
# they not be
_CODE_FENCE = re.compile(r"\A\s*```(?:json)?\s*(.*?)\s*```\s*\Z", re.DOTALL)


class JsonReplyFormatError(ValueError):
    """A model's JSON reply could not be parsed or did not fit the schema.

    Says where and how it failed, as (location, error type) pairs, but never
    contains the reply text: replies can hold user data, and this error ends
    up in logs.
    """

    def __init__(
        self,
        schema_name: str,
        errors: list[tuple[str, str]],
        reply_length: int,
    ):
        self.schema_name = schema_name
        self.errors = errors
        self.reply_length = reply_length
        where = "; ".join(f"{loc}: {kind}" for loc, kind in errors)
        super().__init__(f"Reply does not fit {schema_name}: {where}")


def _location(loc: tuple) -> str:
    """A Pydantic error location as text: `follow_up_suggestions.0`."""
    return ".".join(str(part) for part in loc) or "(root)"


def parse_json_reply(schema: type[BaseModel], text: str) -> BaseModel:
    original = text
    fenced = _CODE_FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    try:
        return _strip_and_validate(schema, schema.model_validate_json(text))
    except ValidationError as error:
        raise JsonReplyFormatError(
            schema.__name__,
            [(_location(e["loc"]), e["type"]) for e in error.errors()],
            len(original),
        ) from error


def _parse_logging_format_errors(schema: type[BaseModel], reply) -> BaseModel:
    """`parse_json_reply` on a model's reply, logging any format error."""
    try:
        return parse_json_reply(schema, reply.text)
    except JsonReplyFormatError as error:
        logger.warning(
            "json_reply_format_error",
            schema=error.schema_name,
            model_version=reply.response_metadata.get("model_name"),
            errors=error.errors,
            reply_length=error.reply_length,
        )
        raise


def is_gemini_flash(model: Optional[BaseChatModel]) -> bool:
    return (
        isinstance(model, ChatGoogleGenerativeAI)
        and "flash" in model.model.lower()
    )


def resilient_output(
    schema: type[BaseModel], model: Optional[BaseChatModel] = None
) -> Runnable:
    """A model's reply as a `schema` instance, retried and with fallbacks.

    For model calls made from tools and API routes. ModelRetryMiddleware and
    ModelFallbackMiddleware (graph._build_middleware) cover only the agent's
    own calls, and the clients are built with LLM_MAX_RETRIES=0, so a model
    called directly from a tool gets its retries and fallbacks here.
    `model` defaults to SMALL_MODEL followed by SMALL_FALLBACK_MODELS; a
    model passed in is used alone.

    Gemini Flash models are asked for JSON by mime type only, with no
    response schema, and the reply is parsed here: When schema-constrained
    decoding is used they sometimes put control characters where accented
    letters belong (PZB-1243). The JSON instruction is added to the request
    (see `json_output_instruction`). Other models use `with_structured_output`.
    The choice is made per model, so it covers each fallback too.
    """

    instruction = json_output_instruction(schema)

    def build(m: BaseChatModel) -> Runnable:
        if not is_gemini_flash(m):
            return m.with_structured_output(schema)
        return (
            RunnableLambda(lambda value: _with_instruction(value, instruction))
            | m.bind(response_mime_type="application/json")
            | RunnableLambda(
                lambda reply: _parse_logging_format_errors(schema, reply)
            )
        )

    return _with_retries_and_fallbacks(schema, model, build)


def _with_instruction(value, instruction: str) -> list:
    """The messages of `value` with `instruction` after the last user
    message's text, or as a new user message if the last one isn't a user's.
    """
    if isinstance(value, PromptValue):
        messages = value.to_messages()
    elif isinstance(value, str):
        messages = [HumanMessage(content=value)]
    else:
        messages = convert_to_messages(value)
    last = messages[-1] if messages else None
    if isinstance(last, HumanMessage) and isinstance(last.content, str):
        messages[-1] = last.model_copy(
            update={"content": f"{last.content}\n\n{instruction}"}
        )
    else:
        messages.append(HumanMessage(content=instruction))
    return messages


def json_output_instruction(schema: type[BaseModel]) -> str:
    """The prompt line that asks for a JSON reply fitting `schema`.

    Flat schemas get their keys listed (`json_reply_instruction`). Others get
    the JSON Schema itself.
    """
    try:
        return json_reply_instruction(schema)
    except TypeError:
        return (
            "Reply with a single JSON object and nothing else, matching this "
            "JSON Schema. Do not wrap it in code fences.\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)
        )
