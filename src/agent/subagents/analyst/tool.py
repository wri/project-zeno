import asyncio
import re
from base64 import b64encode
from typing import Annotated, Dict, List, Literal, Optional, Union

import pandas as pd
import structlog
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langchain_core.tools.base import InjectedToolCallId
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from src.agent.datasets.config import DATASETS, catalog_entry
from src.agent.datasets.curated_only import (
    CURATED_ONLY_TOOL_INSTRUCTION,
    is_curated_only,
)
from src.agent.datasets.handlers.analytics_handler import (
    LAND_GHG_INVENTORY_ID,
    merge_lgms_sections,
)
from src.agent.datasets.palette import get_dataset_palette
from src.agent.display_state import display_state
from src.agent.i18n import t
from src.agent.language import DEFAULT_LANGUAGE, language_name
from src.agent.subagents.analyst.charts import (
    Insight,
    InsightChart,
    resolve_chart_colors,
)
from src.agent.subagents.analyst.code_executors import GeminiCodeExecutor
from src.agent.subagents.analyst.code_executors.base import (
    ChartInsight,
    MultiChartInsight,
    PartType,
)
from src.agent.subagents.analyst.prompts import EXECUTOR_WORKFLOW
from src.agent.subagents.analyst.text_generator import InsightTextGenerator
from src.agent.tool_spec import ToolCategory, ToolSpec
from src.agent.tools.inspect_view_context import format_chart_data
from src.agent.tools.pull_data import fetch_statistics_from_url
from src.api.repositories.insight_writer import persist_insight
from src.api.repositories.statistics_reader import (
    StatisticsNotFound,
    load_statistics,
)
from src.api.services.analysis_inputs import inputs_from_statistics
from src.shared.logging_config import get_logger
from src.shared.request_context import current_user_id

logger = get_logger(__name__)

# Generous cap on the executor-output text forwarded to the text-generator
# stage — bounds prompt size against a verbose print (e.g. a full df dump)
# without dropping the pre-computed totals we actually want it grounded in.
MAX_EXECUTOR_CONTEXT_CHARS = 20_000


async def _extract_inline_statistics_data(data: dict) -> dict | None:
    inline_data = data.get("data")
    if not inline_data:
        return None
    if isinstance(inline_data, dict) and set(inline_data.keys()) == {"data"}:
        return inline_data["data"]
    return inline_data


async def _load_statistics_data(data: dict) -> dict | None:
    # If data is inline already, return it
    legacy_data = await _extract_inline_statistics_data(data)
    if legacy_data:
        return legacy_data
    # Otherwise, fetch from source URL and re-apply the aoi_id→name mapping so
    # chart labels stay readable (the raw API result doesn't include names).
    source_url = data.get("source_url")
    if source_url:
        raw = await fetch_statistics_from_url(source_url)
        # LGMS returns a per-section result; flatten it into one table (the
        # analyst re-fetches raw data, so this must happen here too).
        if raw and data.get("dataset_id") == LAND_GHG_INVENTORY_ID:
            raw = merge_lgms_sections(raw)
        if raw and (mapping := data.get("aoi_id_to_name")):
            raw["name"] = [mapping.get(i, i) for i in raw.get("aoi_id", [])]
        return raw

    return None


async def prepare_dataframes(
    statistics: list[dict],
) -> tuple[List[tuple[pd.DataFrame, str]], List, List[dict]]:
    """
    Prepare DataFrames from raw data for code executor.

    Fetches ID-backed data by source URL, while keeping older inline-data
    thread state working. A statistic whose data does not load gets no
    dataframe, so `input_file_{i}` indexes the third list (the statistics
    that loaded, parallel to the dataframes), not `statistics`.
    """
    raw_results = await asyncio.gather(
        *[_load_statistics_data(s) for s in statistics]
    )

    dataframes = []
    source_urls = []
    loaded = []

    for data, raw_data in zip(statistics, raw_results):
        if not raw_data:
            continue

        df = pd.DataFrame(raw_data)
        if len(df) > 1:
            constants = df.nunique() == 1
            logger.debug(
                f"Dropping constant columns: {list(df.columns[constants])}"
            )
            df = df.drop(columns=df.columns[constants])

        param_parts = []
        if data.get("context_layer"):
            param_parts.append(f"context_layer={data['context_layer']}")
        for param in data.get("parameters") or []:
            values = ", ".join(str(v) for v in param["values"])
            param_parts.append(f"{param['name']}={values}")
        param_suffix = f" [{', '.join(param_parts)}]" if param_parts else ""
        display_name = f"{', '.join(data['aoi_names'])} — {data['dataset_name']} ({data['start_date']} to {data['end_date']}){param_suffix}"
        dataframes.append((df, display_name))
        source_urls.append(data.get("source_url", ""))
        loaded.append(data)

        logger.info(f"Prepared: {display_name}")

    return dataframes, source_urls, loaded


def _extract_statistics_ids(statistics: list[dict]) -> list[str]:
    """The ids of these pulls, in order, each once."""
    return list(
        dict.fromkeys(
            stat["id"]
            for stat in statistics
            if isinstance(stat, dict) and stat.get("id")
        )
    )


def _links_of(
    pulls: list[dict],
) -> tuple[list[str], bool, Optional[list[dict]]]:
    """What an insight records of the pulls it used: the ids to link, whether
    the links are exact, and its ``analysis_inputs``.

    One place works out all three so the chat stream and the API agree. A
    pull without an id (state from before pulls were stored) cannot be
    linked, so the links are not exact and, as a partial label is worse than
    none, the inputs are None.
    """
    exact = all(pull.get("id") for pull in pulls)
    return (
        _extract_statistics_ids(pulls),
        exact,
        inputs_from_statistics(pulls) if exact else None,
    )


def replace_csv_paths_with_urls(
    code_block: str, source_urls: List[str], read_files: set[int]
) -> str:
    """
    Replace CSV file paths in code blocks with URL-based data loading.

    This function replaces references to input_file_{i}.csv with code that
    reads data from the corresponding source URL using pd.read_json().

    Args:
        code_block: Code block string that may contain CSV file references
        source_urls: List of source URLs corresponding to input_file_{i}.csv files
        read_files: Receives the index {i} of every input file the code names,
            also one with no source URL. A quoted file name counts as read,
            also inside a comment. An unquoted mention, or a name built at
            run time such as in an f-string, is not seen.

    Returns:
        List of code blocks with CSV paths replaced by URL-based loading

    Example:
        Input code: df = pd.read_csv("input_file_0.csv")
        Output code:
            df = pd.DataFrame(pd.read_json("https://analytics.globalnaturewatch.org/...")["data"]["result"])
    """
    # Pattern to match pd.read_csv("input_file_{i}.csv") or pd.read_csv('input_file_{i}.csv')
    # Also handles variations like pd.read_csv( "input_file_0.csv" ) with spaces
    pattern = r'pd\.read_csv\s*\(\s*["\']input_file_(\d+)\.csv["\']\s*\)'

    def replace_match(match):
        file_index = int(match.group(1))
        read_files.add(file_index)
        if file_index < len(source_urls) and source_urls[file_index]:
            url = source_urls[file_index]
            # Replace the entire pd.read_csv(...) call with URL-based loading
            return f'pd.DataFrame(pd.read_json("{url}")["data"]["result"])'
        else:
            # If URL not available, return original match
            logger.warning(
                f"No source URL found for input_file_{file_index}.csv"
            )
            return match.group(0)

    # Replace all occurrences
    code_block = re.sub(pattern, replace_match, code_block)

    # Also handle standalone file references (e.g., "input_file_0.csv" as a string)
    # This is less common but might occur in some contexts
    standalone_pattern = r'["\']input_file_(\d+)\.csv["\']'

    def replace_standalone(match):
        file_index = int(match.group(1))
        read_files.add(file_index)
        if file_index < len(source_urls) and source_urls[file_index]:
            url = source_urls[file_index]
            # Replace with URL string
            return f'"{url}"'
        else:
            logger.warning(
                f"No source URL found for input_file_{file_index}.csv"
            )
            return match.group(0)

    code_block = re.sub(standalone_pattern, replace_standalone, code_block)
    return code_block


def build_analysis_prompt(
    query: str,
    file_references: str,
    dataset_guidelines: str = "",
    dataset_cautions: str = "",
    code_instructions: Optional[str] = None,
    context_layer: Optional[str] = None,
    language: str = DEFAULT_LANGUAGE,
    category_slug_hints: Optional[str] = None,
) -> str:
    """
    Build the analysis prompt for the code executor.

    Args:
        query: User's analysis query
        file_references: Executor-specific file reference section
        dataset_guidelines: Dataset-specific instructions for metric selection
        dataset_cautions: Dataset-specific cautions
        code_instructions: Dataset-specific chart type and data shaping rules (tiered PoC)
        context_layer: Active context layer name, if any (e.g. "driver")
        language: Conversation language for human-readable chart text (titles,
            axis/series labels) — column/field names stay English identifiers
        category_slug_hints: "label_en -> slug" lines from the dataset's color
            registry entry, if it has one — see EXECUTOR_WORKFLOW's stable
            category slug column instructions.

    Returns:
        Formatted prompt string
    """
    guidelines_section = ""
    if dataset_guidelines:
        guidelines_section = f"""
### Dataset-Specific Guidelines (IMPORTANT - follow these for metric selection):
{dataset_guidelines}
---
"""

    cautions_section = ""
    if dataset_cautions:
        cautions_section = f"""
### Dataset-Specific Cautions:
{dataset_cautions}
---
"""

    dataset_rules_section = ""
    if code_instructions:
        header = "### DATASET-SPECIFIC RULES (follow these strictly):\n"
        if context_layer:
            header += f"Active context layer: {context_layer}\n"
        dataset_rules_section = f"""
{header}
{code_instructions}

---
"""

    slug_hints_section = ""
    if category_slug_hints:
        slug_hints_section = f"""
### STABLE CATEGORY SLUGS (for the `__slug` sibling column — see workflow step 3c):
{category_slug_hints}
---
"""

    return f"""### User Query:
{query}


You have access to the following datasets (read-only):
{file_references}

For your text output , don't use first person, but imperative or neutral language.

For example: "I will begin by loading and examining" -> "Load and examine"

Write any human-readable text in the chart spec (chart title, axis labels,
series/legend labels) in {language_name(language)} — column/field names in
the saved data (e.g. 'date', 'value', 'category') stay English identifiers
regardless of language.
---
{guidelines_section}
{dataset_rules_section}
{slug_hints_section}
{cautions_section}

{EXECUTOR_WORKFLOW}

   Here is the JSON schema for the insight:
   {MultiChartInsight.model_json_schema()}

   Here is the JSON schema for the chart data:
   {ChartInsight.model_json_schema()}
"""


def _error_command(message: str, tool_call_id: Optional[str]) -> Command:
    return Command(
        update={
            "messages": [
                ToolMessage(
                    content=message,
                    tool_call_id=tool_call_id,
                    status="error",
                )
            ]
        }
    )


def _encode_parts(parts: list) -> list[dict]:
    return [
        {
            "type": part.type.value,
            "content": b64encode(part.content.encode("utf-8")).decode("utf-8"),
        }
        for part in parts
    ]


async def _build_tool_message(
    insight: Insight,
    dataset_cautions: Optional[str] = None,
    language: str = DEFAULT_LANGUAGE,
) -> str:
    """Human-feedback message summarizing the generated charts + insight.

    It has the dataset cautions: the dataset can come from a UI selection,
    with no pick_dataset message in the thread. It has no follow-up
    suggestions (the insight card shows them)."""
    tool_message = (
        await t(
            "analyst.generated_charts",
            language,
            count=len(insight.charts),
        )
        + "\n"
    )
    tool_message += (
        await t("analyst.key_finding", language, text=insight.primary_insight)
        + "\n\n"
    )
    for idx, chart in enumerate(insight.charts, 1):
        tool_message += (
            await t(
                "analyst.chart_label", language, idx=idx, title=chart.title
            )
            + "\n"
        )

    for chart in insight.charts:
        tool_message += "\n" + await format_chart_data(chart, language)

    if dataset_cautions:
        header = await t("analyst.dataset_cautions_header", language)
        tool_message += f"\n\n{header}\n{dataset_cautions.strip()}"
    return tool_message


def _period(rows: list[dict], statistics: dict) -> str:
    """The years the rows cover, or the pulled date range without them."""
    years = sorted({r["year"] for r in rows if r.get("year") is not None})
    if years:
        first, last = years[0], years[-1]
        return str(first) if first == last else f"{first}–{last}"
    return f"{statistics.get('start_date')} – {statistics.get('end_date')}"


async def _build_curated_only_tool_message(
    insight: Insight, language: str = DEFAULT_LANGUAGE
) -> str:
    """Tool message for a curated-only insight: chart titles and the
    no-interpretation instruction. It carries no chart rows, so the
    orchestrator has no values to interpret."""
    lines = [
        await t(
            "analyst.generated_charts", language, count=len(insight.charts)
        )
    ]
    for idx, chart in enumerate(insight.charts, 1):
        lines.append(
            await t(
                "analyst.chart_label", language, idx=idx, title=chart.title
            )
        )
    return "\n".join(lines) + "\n\n" + CURATED_ONLY_TOOL_INSTRUCTION


# The route that the orchestrator selects for a chart (curated charts first).
ChartRoute = Literal["standard", "custom"]


def _catalog_cautions(dataset_id: Optional[int]) -> Optional[str]:
    """The catalog cautions of a dataset, or None."""
    for entry in DATASETS:
        if entry["dataset_id"] == dataset_id:
            return entry.get("cautions")
    return None


async def _persist_curated(
    insight: Insight,
    statistics: dict,
    content: str,
    tool_call_id: Optional[str],
) -> Command:
    """Persist a curated insight of one pull and return the state update.
    The update has the same fields as the code executor path."""
    # Both curated routes build the charts from this one pull only.
    statistics_ids, exact, analysis_inputs = _links_of([statistics])
    ctx = structlog.contextvars.get_contextvars()
    insight_id = await persist_insight(
        insight,
        user_id=current_user_id(),
        thread_id=ctx.get("thread_id", ""),
        statistics_ids=statistics_ids,
        statistics_ids_exact=exact,
        codeact_parts=[],
    )
    logger.info(f"Persisted curated insight to DB: {insight_id}")

    return Command(
        update={
            "insight_id": insight_id,
            "analysis_inputs": analysis_inputs,
            "insight": insight.primary_insight,
            "follow_up_suggestions": [],
            "codeact_parts": [],
            "charts_data": [
                c.to_frontend_dict(insight_id) for c in insight.charts
            ],
            "messages": [
                ToolMessage(
                    content=content,
                    tool_call_id=tool_call_id,
                    status="success",
                    response_metadata={"msg_type": "human_feedback"},
                )
            ],
        }
    )


class Analyst:
    """Insight subagent: turns pulled data into a chart artifact.

    Used as a tool by the orchestrator via `generate_insights`. The pipeline has
    two independent stages: (1) build charts from the pulled data via the LLM
    code executor, and (2) generate the narrative insight text from those
    charts. It then persists the insight + charts and updates state.
    """

    async def _resolve_charts(
        self,
        query: str,
        statistics: list[dict],
        dataset: dict,
        language: str = DEFAULT_LANGUAGE,
    ) -> tuple[
        Optional[list[InsightChart]],
        list[dict],
        str,
        list[dict],
        Optional[str],
    ]:
        """Build charts via the LLM code executor.

        Returns (charts, encoded_codeact_parts, executor_context,
        read_statistics, error_message). `executor_context` is the
        concatenated execution-output text (printed totals, key statistics)
        for the text-generator stage. `read_statistics` are the pulls the
        code read, in pull order, which can be none. On success `charts` is
        non-empty and error is None. On failure `charts` is None and a
        user-facing error message is returned.
        """
        dataframes, source_urls, loaded = await prepare_dataframes(statistics)
        logger.info(f"Prepared {len(dataframes)} dataframes for analysis")

        # When a dataset provides code_instructions, use those and drop
        # prompt_instructions to avoid sending overlapping guidance.
        code_instructions = dataset.get("code_instructions")
        dataset_guidelines = (
            "" if code_instructions else dataset.get("prompt_instructions", "")
        )
        dataset_cautions = dataset.get(
            "cautions", "No specific dataset cautions provided."
        )

        dataset_id = dataset.get("dataset_id")
        palette = (
            get_dataset_palette(dataset_id) if dataset_id is not None else None
        )
        category_slug_hints = (
            "\n".join(
                f'- "{category["label_en"]}" -> {category["slug"]}'
                for category in palette["categories"]
            )
            if palette and palette["categories"]
            else None
        )

        executor = GeminiCodeExecutor()
        analysis_prompt = build_analysis_prompt(
            query,
            executor.build_file_references(dataframes),
            dataset_guidelines=dataset_guidelines,
            dataset_cautions=dataset_cautions,
            code_instructions=code_instructions,
            context_layer=dataset.get("context_layer"),
            language=language,
            category_slug_hints=category_slug_hints,
        )
        logger.debug(f"Analysis prompt:\n{analysis_prompt}")

        file_refs = await executor.prepare_dataframes(dataframes)
        result = await executor.execute(analysis_prompt, file_refs)

        text_output = " ".join(
            part.content
            for part in result.parts
            if part.type == PartType.TEXT_OUTPUT
        )
        if result.error:
            logger.error(f"Code execution error: {result.error}")
            return None, [], "", [], f"Analysis failed: {result.error}"
        if not result.chart_data:
            logger.error("No chart data generated")
            return (
                None,
                [],
                "",
                [],
                f"Failed to generate chart data. Feedback:{text_output}",
            )
        if result.insight is None or not result.insight.charts:
            logger.error("No chart insight generated")
            return (
                None,
                [],
                "",
                [],
                f"Failed to generate chart insight. Feedback:{text_output}",
            )

        # The swap records which input files the code read. `statistics`
        # holds every pull of the thread, so the insight links only these.
        read_files: set[int] = set()
        for part in result.parts:
            if part.type == PartType.CODE_BLOCK:
                part.content = replace_csv_paths_with_urls(
                    part.content, source_urls, read_files
                )
        read_statistics = []
        for index in sorted(read_files):
            if index < len(loaded):
                read_statistics.append(loaded[index])
            else:
                logger.warning(
                    "statistics_unknown_input_file",
                    index=index,
                    input_files=len(loaded),
                )
        if not read_statistics:
            logger.warning(
                "statistics_not_linked",
                reason="the code read no input file",
                input_files=len(loaded),
            )

        charts = [
            resolve_chart_colors(
                InsightChart.from_chart_insight(chart, result.chart_data, idx),
                dataset_id,
            )
            for idx, chart in enumerate(result.insight.charts)
        ]
        # Collect execution-output text (printed totals, statistics) so the
        # text-generator stage can ground its narrative in pre-computed values
        # instead of re-deriving them from chart rows.
        executor_context = "\n---\n".join(
            part.content
            for part in result.parts
            if part.type == PartType.EXECUTION_OUTPUT
        )
        if len(executor_context) > MAX_EXECUTOR_CONTEXT_CHARS:
            executor_context = (
                executor_context[:MAX_EXECUTOR_CONTEXT_CHARS]
                + "\n...[truncated]"
            )
        return (
            charts,
            _encode_parts(result.parts),
            executor_context,
            read_statistics,
            None,
        )

    async def analyze(
        self,
        query: str,
        statistics: list[dict],
        dataset: Optional[dict] = None,
        tool_call_id: Optional[str] = None,
        language: str = DEFAULT_LANGUAGE,
        chart: Optional[ChartRoute] = None,
    ) -> Command:
        """Analyze pulled data and produce one chart insight.

        ``chart`` is None only for internal callers that skip the curated
        route: the code executor draws the chart. "standard" shows the curated
        chart of the latest pull when the code gate passes, else the code
        executor runs. "custom" always runs the code executor.
        """
        logger.info("ANALYST: generating insight")
        logger.debug(f"Generating insights for query: {query}")
        dataset = dataset or {}

        # A curated-only dataset gets its standard charts whatever the query
        # asks for. Only the latest pull counts: `statistics` holds every
        # pull of the thread.
        latest = statistics[-1] if statistics else {}
        if is_curated_only(latest.get("dataset_id")):
            return await self._analyze_curated_only(
                latest, tool_call_id, language
            )
        if chart == "standard":
            curated = await self._analyze_curated(
                latest, tool_call_id, language
            )
            if curated is not None:
                return curated
        # Never hand a curated-only pull to the code executor, also not as
        # context for another dataset's insight.
        statistics = [
            s for s in statistics if not is_curated_only(s.get("dataset_id"))
        ]
        if not statistics:
            return _error_command(
                "No pulled data available for a custom insight. Pull data "
                "for the dataset first.",
                tool_call_id,
            )
        # STAGE 1: build charts from the pulled data.
        (
            charts,
            codeact_parts,
            executor_context,
            read_statistics,
            error,
        ) = await self._resolve_charts(
            query,
            statistics,
            dataset,
            language,
        )
        if error or not charts:
            return _error_command(
                error or "Failed to generate charts.", tool_call_id
            )

        # STAGE 2: generate insight text from the resolved charts.
        text = await InsightTextGenerator().generate(
            charts,
            dataset,
            query,
            executor_context=executor_context,
            language=language,
        )
        primary_insight = text.primary_insight
        follow_up_suggestions = text.follow_up_suggestions

        insight = Insight(
            charts=charts,
            primary_insight=primary_insight,
            follow_up_suggestions=follow_up_suggestions,
        ).stamp_insight()

        # PERSIST + STATE.
        ctx = structlog.contextvars.get_contextvars()
        statistics_ids, exact, analysis_inputs = _links_of(read_statistics)
        insight_id = await persist_insight(
            insight,
            user_id=current_user_id(),
            thread_id=ctx.get("thread_id", ""),
            statistics_ids=statistics_ids,
            statistics_ids_exact=exact,
            codeact_parts=codeact_parts,
        )
        logger.info(f"Persisted insight to DB: {insight_id}")

        updated_state = {
            "insight_id": insight_id,
            "analysis_inputs": analysis_inputs,
            "insight": insight.primary_insight,
            "follow_up_suggestions": insight.follow_up_suggestions,
            "codeact_parts": codeact_parts,
            "charts_data": [
                c.to_frontend_dict(insight_id) for c in insight.charts
            ],
            "messages": [
                ToolMessage(
                    content=await _build_tool_message(
                        insight,
                        dataset.get("cautions")
                        or _catalog_cautions(dataset.get("dataset_id")),
                        language,
                    ),
                    tool_call_id=tool_call_id,
                    status="success",
                    response_metadata={"msg_type": "human_feedback"},
                )
            ],
        }
        return Command(update=updated_state)

    async def _analyze_curated_only(
        self,
        statistics: dict,
        tool_call_id: Optional[str] = None,
        language: str = DEFAULT_LANGUAGE,
    ) -> Command:
        """Standard charts for one curated-only pull, with no model in the loop.

        No code executor and no text generator: the narrative is a fixed
        sentence, so no model writes anything about the data.
        """
        # Deferred: the chart generators import `analyst.charts`, whose
        # package init imports this module.
        from src.api.services.charts import column_to_rows
        from src.api.services.charts.curated import build_curated_charts

        dataset_id = statistics["dataset_id"]
        dataset_name = statistics.get("dataset_name", "")
        aoi_names = statistics.get("aoi_names") or []
        logger.info("ANALYST: curated-only insight", dataset_id=dataset_id)

        if len(aoi_names) != 1:
            return _error_command(
                f"Horizon shows {dataset_name} for one area at a time; it "
                "does not yet support comparing or ranking areas. Tell the "
                "user politely that this is a Horizon limitation, not a "
                "limitation of the data, and ask them to choose one area. "
                "No chart was produced for this request — do not describe "
                "any chart, graph, or comparison as having been shown.",
                tool_call_id,
            )

        raw = await _load_statistics_data(statistics)
        rows = column_to_rows(raw) if raw else []
        charts = (
            await build_curated_charts(dataset_id, rows, language)
            if rows
            else []
        )
        if not any(chart.chart_data for chart in charts):
            return _error_command(
                f"No {dataset_name} data is available for {aoi_names[0]}. "
                "Tell the user politely; do not try another analysis.",
                tool_call_id,
            )

        insight = Insight(
            charts=charts,
            primary_insight=await t(
                "analyst.curated_only_insight",
                language,
                dataset_name=dataset_name,
                area=aoi_names[0],
                period=_period(rows, statistics),
            ),
            follow_up_suggestions=[],
        ).stamp_insight()

        return await _persist_curated(
            insight,
            statistics,
            await _build_curated_only_tool_message(insight, language),
            tool_call_id,
        )

    async def _analyze_curated(
        self,
        statistics: dict,
        tool_call_id: Optional[str] = None,
        language: str = DEFAULT_LANGUAGE,
    ) -> Optional[Command]:
        """The curated chart of one pull, when the code gate passes; None
        when it fails, and the code executor must draw the chart.

        No model runs: the insight gets a fixed caption, and the tool
        message gives the orchestrator the rows and the facts to answer
        from (docs/curated-charts-first-plan.md).
        """
        # Deferred: the chart services import `analyst.charts`, whose
        # package init imports this module.
        from src.api.services.charts.views import agent_views

        dataset_id = statistics.get("dataset_id")
        # No fetch for a dataset that has no curated view.
        if dataset_id is None or not agent_views(dataset_id):
            return None
        # Any error before the insight is saved gives the chart of the code
        # executor, as before this route: for example an alert tier or a
        # driver column that a generator does not know, or a class label
        # that the catalog does not have.
        try:
            built = await _build_curated_insight(statistics, language)
        except Exception:
            logger.exception(
                "ANALYST: curated chart failed, using the code executor",
                dataset_id=dataset_id,
            )
            return None
        if built is None:
            return None
        insight, message = built
        return await _persist_curated(
            insight, statistics, message, tool_call_id
        )


async def _build_curated_insight(
    statistics: dict, language: str
) -> Optional[tuple[Insight, str]]:
    """The curated insight of one pull and its tool message; None when the
    code gate fails. Saves nothing."""
    # Deferred: the chart services import `analyst.charts`, whose package
    # init imports this module.
    from src.agent.subagents.analyst.curated_first import (
        build_curated_tool_message,
        curated_caption,
        fill_missing_years,
        unshown_columns,
        with_data_period,
    )
    from src.api.services.charts import column_to_rows
    from src.api.services.charts.curated import build_curated_charts
    from src.api.services.charts.gate import (
        charts_with_data,
        count_areas,
        view_gate,
    )

    dataset_id = statistics["dataset_id"]
    raw = await _load_statistics_data(statistics)
    rows = column_to_rows(raw) if raw else []
    # The larger of the two counts: an area with no rows still counts.
    area_count = max(
        count_areas(rows, default=0), len(statistics.get("aoi_names") or [])
    )
    gate = view_gate(dataset_id, area_count)
    start, end = statistics.get("start_date"), statistics.get("end_date")
    period = (start, end) if start and end else None
    charts: list[InsightChart] = []
    if rows and gate.passed:
        charts = charts_with_data(
            await build_curated_charts(
                dataset_id,
                rows,
                language,
                titles=gate.title_keys,
                period=period,
                context_layer=statistics.get("context_layer"),
                for_agent=True,
            )
        )
    if not charts:
        logger.info(
            "ANALYST: curated gate failed, using the code executor",
            dataset_id=dataset_id,
            reason=gate.reason or "no rows or no chart with data",
        )
        return None
    charts = [fill_missing_years(chart, start, end) for chart in charts]
    logger.info(
        "ANALYST: curated chart",
        dataset_id=dataset_id,
        views=[chart.view_id for chart in charts],
    )

    caption = await curated_caption(
        with_data_period(charts, statistics), language
    )
    insight = Insight(
        charts=charts,
        primary_insight=caption,
        follow_up_suggestions=[],
    ).stamp_insight()
    message = build_curated_tool_message(
        charts,
        statistics,
        caption,
        cautions=_catalog_cautions(dataset_id),
        other_columns=unshown_columns(rows, charts),
        rows=rows,
    )
    return insight, message


def catalog_dataset(statistics: list[dict]) -> dict:
    """The dataset fields the analyst reads, from the catalog entry of the
    latest pull, with that pull's context layer.

    Taken from the pull and not from ``state["dataset"]``: the user can pick
    another dataset after the pull, and the analysis of the pull must keep
    the instructions of its own dataset."""
    if not statistics:
        return {}
    latest = statistics[-1]
    entry = catalog_entry(latest.get("dataset_id"))
    if entry is None:
        return {}
    return {**entry, "context_layer": latest.get("context_layer")}


async def load_pulls(
    statistics_ids: list[str], tool_call_id: Optional[str]
) -> Union[list[dict], Command]:
    """The stored pulls ``statistics_ids`` of the current user, or an error
    command that names the unknown ids."""
    try:
        return await load_statistics(statistics_ids, current_user_id())
    except StatisticsNotFound as e:
        return _error_command(
            f"{e}. Use the statistics_id that pull_data returned.",
            tool_call_id,
        )


async def generate(
    *,
    query: str,
    statistics: list[dict],
    chart: Optional[ChartRoute] = "standard",
    language: str = DEFAULT_LANGUAGE,
    tool_call_id: Optional[str] = None,
) -> Command:
    """Analyse the pulls ``statistics`` (from ``load_pulls``). Reads no
    agent state.

    The agent tool and the MCP server both call it."""
    return await Analyst().analyze(
        query,
        statistics=statistics,
        dataset=catalog_dataset(statistics),
        tool_call_id=tool_call_id,
        language=language,
        chart=chart,
    )


@tool("generate_insights")
async def generate_insights(
    query: str,
    statistics_ids: Optional[list[str]] = None,
    chart: ChartRoute = "standard",
    state: Annotated[Optional[Dict], InjectedState] = None,
    tool_call_id: Annotated[Optional[str], InjectedToolCallId] = None,
) -> Command:
    """Analyze pulled data and produce one chart insight.

    Pass the statistics_id of each pull to analyse in `statistics_ids`, as
    pull_data returned it. A comparison of two datasets needs both ids.

    chart="standard" (the default) shows the standard chart of the dataset
    when one fits the pull, and returns its rows and facts to answer from;
    when none fits, it draws a custom chart. chart="custom" always draws a
    custom chart.
    """
    state = state or {}
    language = state.get("language") or DEFAULT_LANGUAGE
    if not statistics_ids:
        # Transition fallback (one release): the latest pull of the thread.
        latest = (display_state(state).get("statistics") or [])[-1:]
        statistics_ids = [s["id"] for s in latest if s.get("id")]
        logger.warning(
            "generate_insights_without_statistics_ids",
            fallback=statistics_ids,
        )
        if not statistics_ids:
            return _error_command(
                "No statistics available yet. Please pull data first.",
                tool_call_id,
            )
    statistics = await load_pulls(statistics_ids, tool_call_id)
    if isinstance(statistics, Command):
        return statistics
    return await generate(
        query=query,
        statistics=statistics,
        chart=chart,
        language=language,
        tool_call_id=tool_call_id,
    )


# The generate_insights tool: curated charts first (docs/curated-charts-first-plan.md).
SPEC = ToolSpec(
    tool=generate_insights,
    category=ToolCategory.SUBAGENT,
    prompt_fragment=(
        '- generate_insights(query, statistics_ids, chart="standard"|"custom"): '
        "analyst subagent. Turns pulled data into one chart insight. Pass "
        "the statistics_id of each pull to analyse, as pull_data returned "
        'it. chart="standard" (the default) shows '
        "the standard chart of the dataset when one fits the pull, and "
        "returns its figures; when none fits, it draws a custom chart. Use "
        '"standard" for a first analysis of an area and a dataset, and when '
        'you are not sure. Use "custom" only when the user asks for '
        "something that the standard chart does not have: a ranking or a "
        "comparison of areas, a different time step, a calculation across "
        "two datasets, a derived metric, or a change that "
        "update_insight_display cannot make."
    ),
)
