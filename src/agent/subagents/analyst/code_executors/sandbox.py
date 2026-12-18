"""A code sandbox session, behind a small interface that tests can fake.

``E2BSession`` is the only implementation for production. The session has a
stateful Python kernel, and its network allows only the given hosts.
"""

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Protocol

from src.shared.logging_config import get_logger

logger = get_logger(__name__)


@dataclass
class CellOutput:
    """What one code cell printed, and its error if it raised."""

    text: str  # stdout, stderr and the value of the last expression
    error: Optional[str] = None  # "ErrorName: message"


class SandboxSession(Protocol):
    async def run(self, code: str, timeout_s: float) -> CellOutput:
        """Run a cell. Raises if the cell times out or the session is lost."""
        ...

    async def write_file(self, name: str, content: str) -> None: ...

    async def read_file(self, name: str) -> str:
        """The file's text. Raises if the file does not exist."""
        ...

    async def close(self) -> None: ...


# Starts a session. ``hosts`` maps each host that the session can reach to
# the headers that the network proxy adds to each https request to it.
StartSession = Callable[
    [dict[str, dict[str, str]], int], Awaitable[SandboxSession]
]


class E2BSession:
    """A session in an E2B sandbox. Needs ``E2B_API_KEY``."""

    # Retries when E2B limits the rate of new sandboxes. Other start errors
    # (for example a wrong API key) fail at once.
    START_RETRY_DELAYS_S = (1, 2, 4)

    def __init__(self, sandbox) -> None:
        self._sandbox = sandbox

    @classmethod
    async def start(
        cls, hosts: dict[str, dict[str, str]], timeout_s: int
    ) -> "E2BSession":
        from e2b import RateLimitException
        from e2b_code_interpreter import AsyncSandbox

        if hosts:
            # The headers are added by the E2B proxy, outside the sandbox, so
            # the code in the sandbox cannot read them.
            options: dict = {
                "network": {
                    "allow_out": sorted(hosts),
                    "deny_out": ["0.0.0.0/0"],
                    "rules": {
                        host: [{"transform": {"headers": headers}}]
                        for host, headers in hosts.items()
                        if headers
                    },
                }
            }
        else:
            options = {"allow_internet_access": False}

        for delay in (*cls.START_RETRY_DELAYS_S, None):
            try:
                sandbox = await AsyncSandbox.create(
                    timeout=timeout_s, **options
                )
                return cls(sandbox)
            except RateLimitException as e:
                if delay is None:
                    raise
                logger.warning(
                    "sandbox_start_retry", error=str(e)[:200], delay_s=delay
                )
                await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    async def run(self, code: str, timeout_s: float) -> CellOutput:
        execution = await self._sandbox.run_code(code, timeout=timeout_s)
        text = "".join(execution.logs.stdout) + "".join(execution.logs.stderr)
        if execution.text:
            text += ("\n" if text else "") + execution.text
        error = (
            f"{execution.error.name}: {execution.error.value}"
            if execution.error
            else None
        )
        return CellOutput(text=text, error=error)

    async def write_file(self, name: str, content: str) -> None:
        await self._sandbox.files.write(name, content)

    async def read_file(self, name: str) -> str:
        return await self._sandbox.files.read(name)

    async def close(self) -> None:
        await self._sandbox.kill()
