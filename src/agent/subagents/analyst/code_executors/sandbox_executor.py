"""Code executor that runs model-written code in a sandbox (E2B).

A model from MODEL_REGISTRY (``CODING_MODEL``) writes the code with one
tool, ``run_python``. The sandbox has a stateful Python kernel and can reach
only the analytics API. The agent does not fetch the pulls: a setup cell
defines ``load_pull(pull_id)``, which fetches a pull and prepares it with
the same code as ``prepare_dataframes`` (``src/agent/datasets/pull_table.py``).
See docs/external-code-sandbox-plan.md.
"""

import io
import json
import re
import time
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

import pandas as pd
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.tool import ToolCall
from langchain_core.tools import tool

from src.agent.config import AgentSettings
from src.agent.datasets import pull_table
from src.agent.datasets.handlers.analytics_handler import (
    analytics_api_base_url,
    analytics_api_headers,
)
from src.agent.subagents.analyst.code_executors.base import (
    AnalysisInput,
    CodeActPart,
    ExecutionResult,
    MultiChartInsight,
    PartType,
    PullRef,
)
from src.agent.subagents.analyst.code_executors.sandbox import (
    E2BSession,
    SandboxSession,
    StartSession,
)
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

OUTPUT_LIMIT = 4000
SETUP_TIMEOUT_S = 60

SYSTEM_NOTE = """You work in a Python sandbox. Run each code block with the `run_python` tool, \
one tool call for each step of the workflow. Variables stay defined between calls. \
Load each pull only with the preloaded `load_pull(pull_id)` helper; the sandbox can reach no \
other host. After `chart_data.csv` and `insight.json` are saved, stop calling tools and reply \
with one short sentence."""

LOAD_RULE = (
    "- Load each dataset with the preloaded helper, exactly as listed above: "
    '`df = load_pull("<pull id>")` (or `pd.read_csv("input_file_{i}.csv")` for '
    "a listed file). The helper fetches the data from the analytics API."
)

# The analytics API headers that the sandbox proxy adds. The code in the
# sandbox never sees them.
_PROXY_HEADERS = ("Authorization", "X-environment")

_LOAD_PULL = re.compile(r"""load_pull\(\s*["']([^"']+)["']\s*\)""")


@tool
def run_python(code: str) -> str:
    """Run Python code in the sandbox and return its printed output and errors."""
    raise NotImplementedError  # the executor runs the code; only the schema is used


def setup_cell(inputs: List[AnalysisInput]) -> str:
    """Python that defines ``load_pull`` and the pulls it can load."""
    pulls = {
        item.pull_id: {"url": item.url, "names": item.names, "lgms": item.lgms}
        for item, _ in inputs
        if isinstance(item, PullRef)
    }
    return f'''
{Path(pull_table.__file__).read_text()}

import json as _json
import time as _time
import urllib.error as _urlerror
import urllib.request as _urlreq

_PULLS = _json.loads({json.dumps(json.dumps(pulls))})


def load_pull(pull_id):
    """Load one pull from the analytics API as a DataFrame."""
    pull = _PULLS[pull_id]
    request = _urlreq.Request(pull["url"], headers={{"Accept": "application/json"}})
    for attempt in range(3):
        try:
            with _urlreq.urlopen(request, timeout=30) as response:
                raw = _json.load(response)["data"]["result"]
            break
        except _urlerror.HTTPError as e:
            if e.code < 500 or attempt == 2:
                raise
        except (_urlerror.URLError, TimeoutError):
            if attempt == 2:
                raise
        _time.sleep(attempt + 1)
    return pull_table(enrich_pull(raw, pull["names"], pull["lgms"]))


print("load_pull is ready for", len(_PULLS), "pulls")
'''


def _truncate(text: str) -> str:
    if len(text) <= OUTPUT_LIMIT:
        return text
    return (
        text[:OUTPUT_LIMIT]
        + f"\n[output truncated: {len(text)} characters in total]"
    )


def _session_hosts(inputs: List[AnalysisInput]) -> dict[str, dict[str, str]]:
    """The hosts of the pulls, with the analytics API headers for its host."""
    analytics_host = urlsplit(analytics_api_base_url()).netloc
    headers = analytics_api_headers()
    proxy_headers = {name: headers[name] for name in _PROXY_HEADERS}
    return {
        host: proxy_headers if host == analytics_host else {}
        for host in sorted(
            {
                urlsplit(item.url).netloc
                for item, _ in inputs
                if isinstance(item, PullRef)
            }
        )
    }


def show_input_files(
    parts: List[CodeActPart], inputs: List[AnalysisInput]
) -> List[CodeActPart]:
    """Change ``load_pull("<id>")`` in the code to ``pd.read_csv("input_file_{i}.csv")``.

    Then the caller changes it to a fetch from the source URL and records
    the pulls that the code read, as for the Gemini executor.
    """
    index = {
        item.pull_id: i
        for i, (item, _) in enumerate(inputs)
        if isinstance(item, PullRef)
    }

    def swap(match: re.Match) -> str:
        i = index.get(match.group(1))
        return (
            match.group(0)
            if i is None
            else f'pd.read_csv("input_file_{i}.csv")'
        )

    return [
        CodeActPart(type=p.type, content=_LOAD_PULL.sub(swap, p.content))
        if p.type == PartType.CODE_BLOCK
        else p
        for p in parts
    ]


class SandboxCodeExecutor:
    """A model loop with a ``run_python`` tool; the code runs in a sandbox."""

    loads_pulls = True
    load_rule = LOAD_RULE

    def __init__(
        self, model=None, start_session: Optional[StartSession] = None
    ):
        from src.agent.llms import MODEL_REGISTRY, _fallbacks_for

        slug = AgentSettings.coding_model
        if model is None:
            if slug not in MODEL_REGISTRY:
                raise ValueError(
                    f"CODE_EXECUTOR=sandbox needs CODING_MODEL in MODEL_REGISTRY, got {slug!r}"
                )
            model = MODEL_REGISTRY[slug]
        fallbacks = [
            m.bind_tools([run_python])
            for m in _fallbacks_for(slug, AgentSettings.coding_fallback_models)
        ]
        runnable = model.bind_tools([run_python]).with_retry(
            stop_after_attempt=3
        )
        self.model = (
            runnable.with_fallbacks(fallbacks) if fallbacks else runnable
        )
        self.model_name = slug
        self.start_session = start_session or E2BSession.start
        self.max_tool_calls = AgentSettings.sandbox_max_tool_calls
        # A model that keeps calling the tool after the limit gets two more
        # turns to stop, and one for the retry turn.
        self.max_model_calls = self.max_tool_calls + 3
        self.cell_timeout_s = AgentSettings.sandbox_cell_timeout_s
        self.session_timeout_s = AgentSettings.sandbox_session_timeout_s

    def build_file_references(self, inputs: List[AnalysisInput]) -> str:
        lines = []
        for i, (item, name) in enumerate(inputs):
            if isinstance(item, PullRef):
                lines.append(f'- load_pull("{item.pull_id}") → {name}')
            else:
                lines.append(f"- input_file_{i}.csv → {name}")
        return "\n".join(lines)

    async def execute(
        self, prompt: str, inputs: List[AnalysisInput]
    ) -> ExecutionResult:
        started = time.monotonic()
        parts: List[CodeActPart] = []
        stats = {
            "model_calls": 0,
            "cells": 0,
            "cell_errors": 0,
            "retry_turn": False,
        }
        try:
            session = await self.start_session(
                _session_hosts(inputs), self.session_timeout_s
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("sandbox_start_failed")
            return ExecutionResult(
                parts=[], chart_data=None, insight=None, error=f"Sandbox: {e}"
            )
        try:
            await self._setup(session, inputs)
            chart_data, insight = await self._loop(
                session, prompt, parts, stats
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("sandbox_execute_failed", **stats)
            return ExecutionResult(
                parts=show_input_files(parts, inputs),
                chart_data=None,
                insight=None,
                error=str(e),
            )
        finally:
            try:
                await session.close()
            except Exception:  # noqa: BLE001
                logger.warning("sandbox_close_failed")
        logger.info(
            "sandbox_execute_done",
            model=self.model_name,
            seconds=round(time.monotonic() - started, 1),
            **stats,
        )
        return ExecutionResult(
            parts=show_input_files(parts, inputs),
            chart_data=chart_data,
            insight=insight,
            error=None,
        )

    async def _setup(
        self, session: SandboxSession, inputs: List[AnalysisInput]
    ) -> None:
        for i, (item, _) in enumerate(inputs):
            if isinstance(item, pd.DataFrame):
                await session.write_file(
                    f"input_file_{i}.csv", item.to_csv(index=False)
                )
        out = await session.run(setup_cell(inputs), timeout_s=SETUP_TIMEOUT_S)
        if out.error:
            raise RuntimeError(f"Sandbox setup failed: {out.error}")

    async def _loop(
        self,
        session: SandboxSession,
        prompt: str,
        parts: List[CodeActPart],
        stats: dict,
    ) -> tuple[Optional[List[dict]], Optional[MultiChartInsight]]:
        """Run the model until it stops, then read the two output files.

        When a file is missing or not valid, the model gets one more turn
        to fix it.
        """
        messages: List[BaseMessage] = [
            SystemMessage(SYSTEM_NOTE),
            HumanMessage(prompt),
        ]
        chart_data = insight = None
        while stats["model_calls"] < self.max_model_calls:
            reply: AIMessage = await self.model.ainvoke(messages)
            stats["model_calls"] += 1
            messages.append(reply)
            if reply.text.strip():
                parts.append(
                    CodeActPart(type=PartType.TEXT_OUTPUT, content=reply.text)
                )
            if reply.tool_calls:
                for call in reply.tool_calls:
                    out = await self._tool_call(session, call, parts, stats)
                    messages.append(ToolMessage(out, tool_call_id=call["id"]))
                continue
            chart_data, insight, problem = await self._read_outputs(session)
            if not problem or stats["retry_turn"]:
                return chart_data, insight
            stats["retry_turn"] = True
            messages.append(
                HumanMessage(f"{problem} Fix this with run_python.")
            )
        logger.warning("sandbox_model_call_limit", **stats)
        chart_data, insight, _ = await self._read_outputs(session)
        return chart_data, insight

    async def _tool_call(
        self,
        session: SandboxSession,
        call: ToolCall,
        parts: List[CodeActPart],
        stats: dict,
    ) -> str:
        code = (call.get("args") or {}).get("code", "")
        parts.append(CodeActPart(type=PartType.CODE_BLOCK, content=code))
        if stats["cells"] >= self.max_tool_calls:
            out = "Tool call limit reached. Do not call run_python again."
        else:
            stats["cells"] += 1
            try:
                cell = await session.run(code, timeout_s=self.cell_timeout_s)
                out = cell.text
                if cell.error:
                    stats["cell_errors"] += 1
                    out += ("\n" if out else "") + cell.error
            except Exception as e:  # noqa: BLE001 - a cell timeout or a lost session
                stats["cell_errors"] += 1
                out = f"Error: {type(e).__name__}: {e}"
            out = _truncate(out or "(no output)")
        parts.append(CodeActPart(type=PartType.EXECUTION_OUTPUT, content=out))
        return out

    async def _read_outputs(
        self, session: SandboxSession
    ) -> tuple[Optional[List[dict]], Optional[MultiChartInsight], str]:
        chart_data = insight = None
        problems = []
        try:
            raw = await session.read_file("chart_data.csv")
            chart_data = pd.read_csv(io.StringIO(raw)).to_dict("records")
            if not chart_data:
                problems.append("chart_data.csv has no rows.")
        except Exception as e:  # noqa: BLE001
            problems.append(
                f"chart_data.csv is missing or not valid ({type(e).__name__})."
            )
        try:
            insight = MultiChartInsight.model_validate_json(
                await session.read_file("insight.json")
            )
        except Exception as e:  # noqa: BLE001
            problems.append(
                f"insight.json is missing or does not match the schema ({str(e)[:300]})."
            )
        return chart_data, insight, " ".join(problems)
