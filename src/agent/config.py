from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings

load_dotenv()


class _AgentSettings(BaseSettings):
    """Agent-specific settings for model configuration."""

    # Model configuration
    model: str = Field(default="gemini", alias="MODEL")
    small_model: str = Field(default="gemini-flash", alias="SMALL_MODEL")
    coding_model: str = Field(
        default="gemini-3.1-pro-preview", alias="CODING_MODEL"
    )
    coding_fallback_models: str = Field(
        default="gemini-2.5-pro,gemini-3-flash-preview",
        alias="CODING_FALLBACK_MODELS",
    )
    fallback_models: str = Field(
        default="gemini-flash,gemini-flash-lite", alias="FALLBACK_MODELS"
    )
    # Models to try, in order, when a SMALL_MODEL call from a tool or API
    # route still fails after its retries (see llms.resilient_output)
    small_fallback_models: str = Field(
        default="gemini-flash-lite", alias="SMALL_FALLBACK_MODELS"
    )

    # Code executor for generate_insights (docs/external-code-sandbox-plan.md).
    # "gemini": Gemini native code execution with CODING_MODEL as a Gemini
    # model ID. "sandbox": CODING_MODEL is a MODEL_REGISTRY slug that writes
    # the code, and an E2B sandbox runs it, loading the pulls from the
    # analytics API. Needs E2B_API_KEY.
    code_executor: str = Field(default="gemini", alias="CODE_EXECUTOR")
    sandbox_max_tool_calls: int = Field(
        default=8, alias="SANDBOX_MAX_TOOL_CALLS"
    )
    sandbox_cell_timeout_s: float = Field(
        default=30.0, alias="SANDBOX_CELL_TIMEOUT_S"
    )
    sandbox_session_timeout_s: int = Field(
        default=180, alias="SANDBOX_SESSION_TIMEOUT_S"
    )

    # OpenRouter backend. Comma-separated OpenRouter model IDs
    # ("deepseek/deepseek-v4-pro,z-ai/glm-5.3"); each is registered in
    # MODEL_REGISTRY under an "or:" slug. Empty means no OpenRouter models.
    # OPENROUTER_API_KEY is read by ChatOpenAI itself, not declared here.
    openrouter_models: str = Field(default="", alias="OPENROUTER_MODELS")
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1", alias="OPENROUTER_BASE_URL"
    )
    # Most open models set no output cap of their own, so a looping model
    # would otherwise burn the whole context window.
    openrouter_max_tokens: int = Field(
        default=16_384, alias="OPENROUTER_MAX_TOKENS"
    )
    # Retries handled by ModelRetryMiddleware, so default should be 0
    # this is only used in unit tests
    llm_max_retries: int = Field(default=0, alias="LLM_MAX_RETRIES")

    # Kill switch for the pick_aoi geocoder's table-aware normalisation
    # (PZB-1272). Set false to search only the place name the geocoder
    # extracted and to choose among candidates with the model again, which
    # is the behaviour that shipped before that change. Extraction still
    # returns the canonical name, alternatives and area type; the geocoder
    # simply ignores them.
    aoi_normalizer_enabled: bool = Field(
        default=True, alias="AOI_NORMALIZER_ENABLED"
    )

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


# Create a singleton instance
AgentSettings = _AgentSettings()
