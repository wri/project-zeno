"""Code executor that runs model-written code in an E2B sandbox.

Any model in MODEL_REGISTRY (``CODING_MODEL``) writes the code with one tool,
``run_python``. The sandbox has a stateful Python kernel and can reach only
the analytics API host. The agent does not fetch the pulls: a setup cell
defines ``load_pull(pull_id)``, which fetches a pull and prepares it the same
way as ``prepare_dataframes`` in ``tool.py`` (area names, LGMS merge,
constant columns). See docs/external-code-sandbox-plan.md.

Eval-branch prototype: the plan's steps 3 to 5 make the production version.
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import re
import time
from dataclasses import dataclass, field
from typing import List, Optional, Union
from urllib.parse import urlsplit

import pandas as pd
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import tool

from src.agent.config import AgentSettings
from src.agent.datasets.handlers import analytics_handler as ah
from src.agent.subagents.analyst.code_executors.base import (
    CodeActPart,
    ExecutionResult,
    MultiChartInsight,
    PartType,
)
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

OUTPUT_LIMIT = 4000
CREATE_RETRY_DELAYS_S = (2, 4, 8, 16, 32)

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


@tool
def run_python(code: str) -> str:
    """Run Python code in the sandbox and return its printed output and errors."""
    raise NotImplementedError  # the executor runs the code; only the schema is used


@dataclass(frozen=True)
class PullRef:
    """A pull that the sandbox loads itself from the analytics API."""

    pull_id: str
    url: str  # https URL of the pull result
    names: dict = field(default_factory=dict)  # aoi_id -> area name
    lgms: bool = False


Input = tuple[Union[PullRef, pd.DataFrame], str]


def pull_ref(statistic: dict) -> Optional[PullRef]:
    """A PullRef for a statistic with a source URL; None for inline data."""
    url = statistic.get("source_url")
    if not url or statistic.get("data"):
        return None
    parts = urlsplit(url)
    return PullRef(
        pull_id=parts.path.rstrip("/").rsplit("/", 1)[-1],
        url=f"https://{parts.netloc}{parts.path}",
        names=dict(statistic.get("aoi_id_to_name") or {}),
        lgms=statistic.get("dataset_id") == ah.LAND_GHG_INVENTORY_ID,
    )


def _setup_cell(inputs: List[Input]) -> str:
    """Python that defines load_pull and its data in the sandbox."""
    pulls = {
        ref.pull_id: {"url": ref.url, "names": ref.names, "lgms": ref.lgms}
        for ref, _ in inputs
        if isinstance(ref, PullRef)
    }
    lgms_code = "\n\n".join(
        [
            f"LGMS_SECTION_CATEGORY = {ah.LGMS_SECTION_CATEGORY!r}",
            f"LGMS_MERGED_COLUMNS = {list(ah.LGMS_MERGED_COLUMNS)!r}",
            f"LGMS_METRIC_COLUMNS = {tuple(ah.LGMS_METRIC_COLUMNS)!r}",
            inspect.getsource(ah._lgms_row_class),
            inspect.getsource(ah.merge_lgms_sections),
        ]
    )
    return f'''
import json as _json, time as _time, urllib.request as _urlreq
from typing import Any
import pandas as pd

{lgms_code}

_PULLS = _json.loads({json.dumps(json.dumps(pulls))})

def load_pull(pull_id):
    """Load one pull from the analytics API as a DataFrame."""
    pull = _PULLS[pull_id]
    last = None
    for attempt in range(3):
        try:
            req = _urlreq.Request(pull["url"], headers={{"Accept": "application/json"}})
            raw = _json.load(_urlreq.urlopen(req, timeout=30))["data"]["result"]
            break
        except Exception as e:
            last = e
            _time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"could not load pull {{pull_id}}: {{last}}")
    if pull["lgms"]:
        raw = merge_lgms_sections(raw)
    if pull["names"] and "aoi_id" in raw:
        raw["name"] = [pull["names"].get(i, i) for i in raw["aoi_id"]]
    df = pd.DataFrame(raw)
    if len(df) > 1:
        df = df.drop(columns=df.columns[df.nunique() == 1])
    return df

print("load_pull ready for", len(_PULLS), "pulls")
'''


def _truncate(text: str) -> str:
    if len(text) <= OUTPUT_LIMIT:
        return text
    return (
        text[:OUTPUT_LIMIT]
        + f"\n[output truncated: {len(text)} characters in total]"
    )


class SandboxCodeExecutor:
    """Model loop with a run_python tool; the code runs in an E2B sandbox."""

    loads_pulls = True

    def __init__(self, model=None):
        from src.agent.llms import MODEL_REGISTRY

        slug = AgentSettings.coding_model
        if model is None:
            if slug not in MODEL_REGISTRY:
                raise ValueError(
                    f"CODE_EXECUTOR=sandbox needs CODING_MODEL in MODEL_REGISTRY, got {slug!r}"
                )
            model = MODEL_REGISTRY[slug]
        self.model_name = slug
        bound = model.bind_tools([run_python])
        fallbacks = [
            MODEL_REGISTRY[m.strip()].bind_tools([run_python])
            for m in AgentSettings.coding_fallback_models.split(",")
            if m.strip() in MODEL_REGISTRY
        ]
        runnable = bound.with_retry(stop_after_attempt=3)
        if fallbacks:
            runnable = runnable.with_fallbacks(fallbacks)
        self.model = runnable
        self.max_tool_calls = AgentSettings.sandbox_max_tool_calls
        self.cell_timeout_s = AgentSettings.sandbox_cell_timeout_s
        self.session_timeout_s = AgentSettings.sandbox_session_timeout_s

    # --- inputs -----------------------------------------------------------

    def pull_inputs(self, statistics: list[dict], display_name):
        """(inputs, source_urls, loaded) with no fetch, or None when a
        statistic has inline data only (then the caller fetches the
        DataFrames as for the Gemini executor)."""
        refs = [pull_ref(s) for s in statistics]
        if not refs or any(r is None for r in refs):
            return None
        inputs = [(r, display_name(s)) for r, s in zip(refs, statistics)]
        return inputs, [s["source_url"] for s in statistics], list(statistics)

    def build_file_references(self, inputs: List[Input]) -> str:
        lines = []
        for i, (item, name) in enumerate(inputs):
            if isinstance(item, PullRef):
                lines.append(f'- load_pull("{item.pull_id}") → {name}')
            else:
                lines.append(f"- input_file_{i}.csv → {name}")
        return "\n".join(lines)

    def adapt_workflow(self, workflow: str) -> str:
        """Swap the read_csv loading rule for the load_pull rule."""
        lines = workflow.split("\n")
        return "\n".join(
            LOAD_RULE if "input_file_{i}.csv" in line else line
            for line in lines
        )

    # --- run --------------------------------------------------------------

    async def _create_sandbox(self, hosts: list[str]):
        from e2b_code_interpreter import AsyncSandbox

        delays = list(CREATE_RETRY_DELAYS_S)
        while True:
            try:
                if hosts:
                    return await AsyncSandbox.create(
                        timeout=self.session_timeout_s,
                        network={
                            "allow_out": hosts,
                            "deny_out": ["0.0.0.0/0"],
                        },
                    )
                return await AsyncSandbox.create(
                    timeout=self.session_timeout_s,
                    allow_internet_access=False,
                )
            except Exception as e:  # noqa: BLE001 - rate limits come as several types
                if not delays:
                    raise
                delay = delays.pop(0)
                logger.warning(
                    "sandbox_create_retry", error=str(e)[:200], delay_s=delay
                )
                await asyncio.sleep(delay)

    async def execute(
        self, prompt: str, inputs: List[Input]
    ) -> ExecutionResult:
        started = time.monotonic()
        parts: List[CodeActPart] = []
        stats = dict(model_calls=0, cells=0, cell_errors=0, retry_turn=False)
        hosts = sorted(
            {
                urlsplit(item.url).netloc
                for item, _ in inputs
                if isinstance(item, PullRef)
            }
        )
        try:
            sb = await self._create_sandbox(hosts)
        except Exception as e:  # noqa: BLE001
            logger.exception("sandbox_create_failed")
            return ExecutionResult(
                parts=[], chart_data=None, insight=None, error=f"Sandbox: {e}"
            )
        try:
            for i, (item, _) in enumerate(inputs):
                if isinstance(item, pd.DataFrame):
                    await sb.files.write(
                        f"input_file_{i}.csv", item.to_csv(index=False)
                    )
            setup = await sb.run_code(_setup_cell(inputs), timeout=60)
            if setup.error:
                raise RuntimeError(
                    f"sandbox setup failed: {setup.error.name}: {setup.error.value}"
                )
            messages: List[BaseMessage] = [
                SystemMessage(SYSTEM_NOTE),
                HumanMessage(prompt),
            ]
            retried = False
            while True:
                await self._loop(sb, messages, parts, stats)
                chart_data, insight, problem = await self._read_outputs(sb)
                if problem and not retried:
                    retried = True
                    stats["retry_turn"] = True
                    messages.append(
                        HumanMessage(f"{problem} Fix this with run_python.")
                    )
                    continue
                break
        except Exception as e:  # noqa: BLE001
            logger.exception("sandbox_execute_failed")
            return ExecutionResult(
                parts=self._rewrite(parts, inputs),
                chart_data=None,
                insight=None,
                error=str(e),
            )
        finally:
            try:
                await sb.kill()
            except Exception:  # noqa: BLE001
                logger.warning("sandbox_kill_failed")
        logger.info(
            "sandbox_execute_done",
            model=self.model_name,
            seconds=round(time.monotonic() - started, 1),
            **stats,
        )
        return ExecutionResult(
            parts=self._rewrite(parts, inputs),
            chart_data=chart_data,
            insight=insight,
            error=None,
        )

    async def _loop(self, sb, messages, parts, stats) -> None:
        while True:
            reply: AIMessage = await self.model.ainvoke(messages)
            stats["model_calls"] += 1
            messages.append(reply)
            text = reply.content if isinstance(reply.content, str) else ""
            if text.strip():
                parts.append(
                    CodeActPart(type=PartType.TEXT_OUTPUT, content=text)
                )
            if not reply.tool_calls:
                return
            for call in reply.tool_calls:
                code = (call.get("args") or {}).get("code", "")
                parts.append(
                    CodeActPart(type=PartType.CODE_BLOCK, content=code)
                )
                if stats["cells"] >= self.max_tool_calls:
                    out = "Tool call limit reached. Do not call run_python again."
                else:
                    stats["cells"] += 1
                    out = await self._run_cell(sb, code, stats)
                parts.append(
                    CodeActPart(type=PartType.EXECUTION_OUTPUT, content=out)
                )
                messages.append(ToolMessage(out, tool_call_id=call["id"]))
            if stats["cells"] >= self.max_tool_calls + 2:
                return

    async def _run_cell(self, sb, code: str, stats) -> str:
        try:
            ex = await sb.run_code(code, timeout=self.cell_timeout_s)
        except Exception as e:  # noqa: BLE001 - a cell timeout or a lost sandbox
            stats["cell_errors"] += 1
            return f"Error: {type(e).__name__}: {e}"
        out = "".join(ex.logs.stdout) + "".join(ex.logs.stderr)
        if ex.text:
            out += ("\n" if out else "") + ex.text
        if ex.error:
            stats["cell_errors"] += 1
            out += f"\n{ex.error.name}: {ex.error.value}"
        return _truncate(out or "(no output)")

    async def _read_outputs(self, sb):
        chart_data = insight = None
        problems = []
        try:
            raw = await sb.files.read("chart_data.csv")
            chart_data = pd.read_csv(io.StringIO(raw)).to_dict("records")
        except Exception as e:  # noqa: BLE001
            problems.append(
                f"chart_data.csv is missing or not valid ({type(e).__name__})."
            )
        try:
            insight = MultiChartInsight.model_validate_json(
                await sb.files.read("insight.json")
            )
        except Exception as e:  # noqa: BLE001
            problems.append(
                f"insight.json is missing or does not match the schema ({str(e)[:300]})."
            )
        return chart_data, insight, " ".join(problems)

    @staticmethod
    def _rewrite(parts: List[CodeActPart], inputs: List[Input]):
        """load_pull("<id>") -> pd.read_csv("input_file_{i}.csv") in the code,
        so the caller's source-URL swap and read record work unchanged."""
        index = {
            item.pull_id: i
            for i, (item, _) in enumerate(inputs)
            if isinstance(item, PullRef)
        }
        if not index:
            return parts
        pattern = re.compile(r"""load_pull\(\s*["']([^"']+)["']\s*\)""")

        def swap(m: re.Match) -> str:
            i = index.get(m.group(1))
            return (
                m.group(0)
                if i is None
                else f'pd.read_csv("input_file_{i}.csv")'
            )

        return [
            CodeActPart(type=p.type, content=pattern.sub(swap, p.content))
            if p.type == PartType.CODE_BLOCK
            else p
            for p in parts
        ]
