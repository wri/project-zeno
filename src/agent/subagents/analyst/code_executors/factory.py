"""Choose the code executor for ``generate_insights``."""

from src.agent.config import AgentSettings
from src.agent.subagents.analyst.code_executors.base import CodeExecutor
from src.agent.subagents.analyst.code_executors.gemini_executor import (
    GeminiCodeExecutor,
)


def make_code_executor() -> CodeExecutor:
    """The code executor to use for one analysis.

    ``CODE_EXECUTOR=gemini`` (default): Gemini native code execution, with
    ``CODING_MODEL`` as a Gemini model ID.
    ``CODE_EXECUTOR=sandbox``: ``CODING_MODEL`` is a MODEL_REGISTRY name that
    writes the code, and an E2B sandbox runs it
    (docs/external-code-sandbox-plan.md).
    """
    if AgentSettings.code_executor == "sandbox":
        # Imported here: the E2B SDK is needed only on this path.
        from src.agent.subagents.analyst.code_executors.sandbox_executor import (
            SandboxCodeExecutor,
        )

        return SandboxCodeExecutor()
    if AgentSettings.code_executor != "gemini":
        raise ValueError(
            "CODE_EXECUTOR must be 'gemini' or 'sandbox', "
            f"got {AgentSettings.code_executor!r}"
        )
    return GeminiCodeExecutor()
