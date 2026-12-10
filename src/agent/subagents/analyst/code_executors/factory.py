"""Choose the code executor for ``generate_insights``."""

from src.agent.config import AgentSettings
from src.agent.subagents.analyst.code_executors.base import CodeExecutor
from src.agent.subagents.analyst.code_executors.gemini_executor import (
    GeminiCodeExecutor,
)


def make_code_executor() -> CodeExecutor:
    """The code executor to use for one analysis.

    ``CODE_EXECUTOR=gemini`` (default): Gemini native code execution.
    ``CODE_EXECUTOR=sandbox``: a registry model writes the code and an E2B
    sandbox runs it (docs/external-code-sandbox-plan.md).
    """
    if AgentSettings.code_executor == "sandbox":
        from src.agent.subagents.analyst.code_executors.sandbox_executor import (
            SandboxCodeExecutor,
        )

        return SandboxCodeExecutor()
    if AgentSettings.code_executor != "gemini":
        raise ValueError(
            f"CODE_EXECUTOR must be 'gemini' or 'sandbox', got {AgentSettings.code_executor!r}"
        )
    return GeminiCodeExecutor()
