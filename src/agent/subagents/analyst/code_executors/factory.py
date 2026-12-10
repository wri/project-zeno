"""Choose the code executor for ``generate_insights``."""

from src.agent.subagents.analyst.code_executors.base import CodeExecutor
from src.agent.subagents.analyst.code_executors.gemini_executor import (
    GeminiCodeExecutor,
)


def make_code_executor() -> CodeExecutor:
    """The code executor to use for one analysis.

    Only the Gemini executor exists now. Callers use this function, not a
    class, so that an executor that runs the code in an external sandbox can
    be added behind a setting (docs/external-code-sandbox-plan.md).
    """
    return GeminiCodeExecutor()
