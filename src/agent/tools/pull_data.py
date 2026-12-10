import asyncio
from dataclasses import dataclass
from typing import Annotated, Dict, Optional

import httpx
import structlog
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langchain_core.tools.base import InjectedToolCallId
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from src.agent.datasets.config import DATASETS
from src.agent.datasets.curated_only import is_curated_only
from src.agent.datasets.handlers.analytics_handler import (
    AnalyticsHandler,
    analytics_api_headers,
)
from src.agent.datasets.handlers.base import DataPullResult
from src.agent.i18n import t
from src.agent.language import DEFAULT_LANGUAGE
from src.agent.selection_refs import (
    SelectionRefError,
    parse_dataset_ref,
    resolve_aois,
)
from src.agent.tool_spec import (
    ToolCategory,
    ToolSpec,
    bound_availability,
)
from src.api.repositories.statistics_writer import (
    PulledStatistics,
    persist_statistics,
)
from src.shared.logging_config import get_logger
from src.shared.request_context import current_user_id

logger = get_logger(__name__)

# The analytics API occasionally stalls for several seconds (PZB-1410).
FETCH_MAX_RETRIES = 3
FETCH_INITIAL_DELAY = 1.0
FETCH_BACKOFF_FACTOR = 2.0


async def fetch_statistics_from_url(source_url: str) -> dict:
    """Fetch raw result data from an analytics source URL.

    The analytics API returns JSON with shape
    ``{"data": {"result": {...}}}``.  Returns the inner ``result`` dict
    so callers never need to deal with the response envelope.

    Transport errors (timeouts, dropped connections) are retried with
    exponential backoff.
    """
    for attempt in range(FETCH_MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    source_url, headers=analytics_api_headers()
                )
            break
        except httpx.TransportError as e:
            if attempt == FETCH_MAX_RETRIES:
                raise
            delay = FETCH_INITIAL_DELAY * FETCH_BACKOFF_FACTOR**attempt
            logger.warning(
                f"Statistics fetch attempt {attempt + 1} failed: {e!r}, "
                f"retrying in {delay:.1f}s"
            )
            await asyncio.sleep(delay)
    response.raise_for_status()
    return response.json()["data"]["result"]


class DataPullOrchestrator:
    """Orchestrates data pulling using appropriate handlers"""

    def __init__(self):
        self.handlers = [
            AnalyticsHandler(),
        ]

    async def pull_data(
        self,
        query: str,
        dataset: Dict,
        start_date: str,
        end_date: str,
        change_over_time_query: bool,
        aois: list[dict],
    ) -> DataPullResult:
        """Pull data using the appropriate handler"""

        # Find appropriate handler
        for handler in self.handlers:
            if handler.can_handle(dataset):
                return await handler.pull_data(
                    query=query,
                    dataset=dataset,
                    start_date=start_date,
                    end_date=end_date,
                    change_over_time_query=change_over_time_query,
                    aois=aois,
                )

        return DataPullResult(
            success=False,
            data={"data": []},
            message=f"No handler found for dataset: {dataset['dataset_name']}. Please ask for data from GFW datasets.",
        )


# Global orchestrator instance
data_pull_orchestrator = DataPullOrchestrator()


def _human_feedback(content: str, tool_call_id: Optional[str]) -> Command:
    """A tool result the user sees and the turn stops on — not an error.

    status="success" keeps it out of the tool-error funnel in
    src.agent.graph; msg_type marks it for the frontend.
    """
    return Command(
        update={
            "messages": [
                ToolMessage(
                    content,
                    tool_call_id=tool_call_id,
                    status="success",
                    response_metadata={"msg_type": "human_feedback"},
                )
            ],
        },
    )


def selection_label(aois: list[dict], selection_name: Optional[str]) -> str:
    """The display name of a selection: the name pick_aoi gave it, else one
    built from the AOI names."""
    if selection_name:
        return selection_name
    names = [aoi["name"] for aoi in aois]
    if len(names) <= 3:
        return ", ".join(names)
    return f"{names[0]}, {names[1]} and {len(names) - 2} other areas"


@dataclass
class PullOutcome:
    """What one pull gives, with no agent state: the message for the model,
    and the values the caller shows or stores.

    ``feedback`` is True for a refusal or a failure that the user must see.
    Then only ``message`` is set."""

    message: str
    feedback: bool = False
    statistics: Optional[dict] = None
    aoi_selection: Optional[dict] = None
    dataset: Optional[dict] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    # The analytics result (one list per column) and whether the dates were
    # fitted to the dataset. Only the MCP view reads them; they do not go
    # into the agent's payload.
    raw: Optional[dict] = None
    date_range_clamped: bool = False


async def pull(
    *,
    aoi_ids: list[str],
    dataset_ref: str,
    query: str = "",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    change_over_time_query: bool = False,
    selection_name: Optional[str] = None,
    language: str = DEFAULT_LANGUAGE,
    thread_id: Optional[str] = None,
) -> PullOutcome:
    """Pull the statistics of the AOIs ``aoi_ids`` for the dataset selection
    ``dataset_ref``, store the pull, and return it.

    Reads no agent state. The agent tool and the MCP server both call it."""
    try:
        selection = parse_dataset_ref(dataset_ref)
    except SelectionRefError as e:
        return PullOutcome(message=str(e), feedback=True)

    # Data-layer guard: never pull a dataset the current agent profile hides.
    entry_name = next(
        (
            d["dataset_name"]
            for d in DATASETS
            if d["dataset_id"] == selection["dataset_id"]
        ),
        "",
    )
    if entry_name in bound_availability().excluded_datasets:
        return PullOutcome(
            message=await t(
                "pull_data.dataset_not_available",
                language,
                dataset_name=entry_name,
            ),
            feedback=True,
        )

    try:
        aois = await resolve_aois(aoi_ids)
    except SelectionRefError as e:
        return PullOutcome(message=str(e), feedback=True)

    # A curated-only dataset has no comparison view: its charts add up every
    # row of a year, so two areas would show as one silent sum.
    if is_curated_only(selection["dataset_id"]) and len(aois) > 1:
        return PullOutcome(
            message=await t(
                "pull_data.single_area_only",
                language,
                dataset_name=entry_name,
            ),
            feedback=True,
        )

    # Deferred: the subagents package imports the analyst, which imports
    # this module.
    from src.agent.subagents.pick_dataset.schema import DatasetOption
    from src.agent.subagents.pick_dataset.tool import build_dataset_result

    option = DatasetOption(
        dataset_id=selection["dataset_id"],
        context_layer=selection["context_layer"],
        selected_layer=selection["selected_layer"],
        parameters=selection["parameters"],
        reason="Given as a dataset reference.",
    )
    dataset_result = await build_dataset_result(option, start_date, end_date)
    dataset = dataset_result.model_dump()
    # build_dataset_result always clamps both dates to the dataset's range.
    if dataset_result.start_date is None or dataset_result.end_date is None:
        raise ValueError("The dataset selection has no date range.")
    effective_start: str = dataset_result.start_date
    effective_end: str = dataset_result.end_date
    range_clamped = (
        start_date is not None and start_date != effective_start
    ) or (end_date is not None and end_date != effective_end)

    if (end_date is not None and end_date < effective_start) or (
        start_date is not None and start_date > effective_end
    ):
        return PullOutcome(
            message=await t(
                "pull_data.date_out_of_range",
                language,
                start_date=start_date,
                end_date=end_date,
                dataset_name=dataset["dataset_name"],
                available_start=effective_start,
                available_end=effective_end,
            ),
            feedback=True,
        )

    aoi_names = [a["name"] for a in aois]
    logger.info(
        f"PULL-DATA-TOOL: AOI: {aoi_names}, Dataset: {dataset['dataset_name']}, Start Date: {effective_start}, End Date: {effective_end}"
    )

    result = await data_pull_orchestrator.pull_data(
        query=query,
        dataset=dataset,
        start_date=effective_start,
        end_date=effective_end,
        change_over_time_query=change_over_time_query,
        aois=aois,
    )
    logger.debug(f"Pull data tool message: {result.message}")

    if not result.success:
        # Keep the handler's reason, so the agent can explain the failure.
        # The reason can hold a full API response with the AOI geometry, so
        # it is cut short.
        return PullOutcome(
            message=await t(
                "pull_data.no_data",
                language,
                dataset_name=dataset["dataset_name"],
            )
            + f"\n\n{(result.message or '')[:500]}",
            feedback=True,
        )

    raw = result.data if isinstance(result.data, dict) else {}
    aoi_id_to_name = dict(zip(raw.get("aoi_id", []), raw.get("name", [])))

    statistics = {
        "dataset_name": dataset["dataset_name"],
        "dataset_id": dataset.get("dataset_id"),
        "start_date": effective_start,
        "end_date": effective_end,
        "source_url": result.analytics_api_url,
        # ID-backed statistics keep state light; fetch data from source_url when needed.
        "data": {},
        "aoi_id_to_name": aoi_id_to_name,
        "aoi_names": aoi_names,
        # src_id is only unique per source, so sources are kept parallel to ids.
        "aoi_ids": [aoi["src_id"] for aoi in aois],
        "aoi_sources": [aoi["source"] for aoi in aois],
        "parameters": dataset.get("parameters"),
        "context_layer": dataset.get("context_layer"),
        "canopy_cover": result.canopy_cover,
    }
    statistics["id"] = await persist_statistics(
        PulledStatistics(
            dataset_id=statistics["dataset_id"],
            dataset_name=statistics["dataset_name"],
            start_date=statistics["start_date"],
            end_date=statistics["end_date"],
            source_url=statistics["source_url"],
            areas=[
                {
                    "name": a["name"],
                    "source": a["source"],
                    "src_id": a["src_id"],
                    "subtype": a["subtype"],
                }
                for a in aois
            ],
            parameters=statistics["parameters"],
            context_layer=statistics["context_layer"],
            canopy_cover=statistics["canopy_cover"],
            aoi_id_to_name=aoi_id_to_name,
        ),
        user_id=current_user_id(),
        thread_id=thread_id,
    )

    label = selection_label(aois, selection_name)
    parts = [result.message] if result.message else []
    if range_clamped:
        parts.append(
            f"Date range was adjusted to the dataset's available range: {effective_start} to {effective_end} "
            f"(requested: {start_date} to {end_date}). Warn the user about this adjustment."
        )
    parts.append(
        f"Pulled {dataset['dataset_name']} for {label} "
        f"({len(aois)} area(s)), {effective_start} to {effective_end}. "
        f"statistics_id: {statistics['id']} (pass it to generate_insights "
        "in statistics_ids)."
    )
    return PullOutcome(
        message="|".join(parts),
        statistics=statistics,
        aoi_selection={"name": label, "aois": aois},
        dataset=dataset,
        start_date=effective_start,
        end_date=effective_end,
        raw=raw,
        date_range_clamped=bool(range_clamped),
    )


@tool("pull_data")
async def pull_data(
    query: str,
    aoi_ids: list[str],
    dataset_ref: str,
    state: Annotated[Dict, InjectedState],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    change_over_time_query: bool = False,
    selection_name: Optional[str] = None,
    tool_call_id: Annotated[Optional[str], InjectedToolCallId] = None,
) -> Command:
    """Pull data for the AOIs `aoi_ids` and the dataset `dataset_ref` between
    start_date and end_date (YYYY-MM-DD).

    Copy `aoi_ids` and `selection_name` from the pick_aoi result and
    `dataset_ref` from the pick_dataset result (or from the session block).
    The result gives a `statistics_id` for generate_insights."""
    language = (state or {}).get("language") or DEFAULT_LANGUAGE
    ctx = structlog.contextvars.get_contextvars()
    outcome = await pull(
        aoi_ids=aoi_ids,
        dataset_ref=dataset_ref,
        query=query,
        start_date=start_date,
        end_date=end_date,
        change_over_time_query=change_over_time_query,
        selection_name=selection_name,
        language=language,
        thread_id=ctx.get("thread_id"),
    )
    if outcome.feedback:
        return _human_feedback(outcome.message, tool_call_id)

    # The map shows what was pulled: the AOIs and the dataset of this call,
    # which can come from an earlier turn.
    return Command(
        update={
            "statistics": [outcome.statistics],
            "aoi_selection": outcome.aoi_selection,
            "dataset": outcome.dataset,
            "start_date": outcome.start_date,
            "end_date": outcome.end_date,
            "messages": [
                ToolMessage(content=outcome.message, tool_call_id=tool_call_id)
            ],
        }
    )


SPEC = ToolSpec(
    tool=pull_data,
    category=ToolCategory.PRIMITIVE,
    prompt_fragment="- pull_data(query, aoi_ids, dataset_ref, selection_name?): fetch data for the given AOI ids and dataset reference. Copy aoi_ids and selection_name from pick_aoi and dataset_ref from pick_dataset (or from the session block). Returns a statistics_id.",
)
