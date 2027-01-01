"""Turn one prompt into a plan for the map, with no agent.

Two decider calls (see `decider.py`) answer choice questions:

- Call 1: the dataset, the scope (one area, or several), the words that
  name the area, and the time. The time options are the groups of words
  that a calendar rule knows (`words.time_options`), each with its dates.
  When the request names no time that the rules know, the `period` options
  (e.g. "the last 5 years") give the time.
- Then `search_aois` runs on the place words, and call 2 selects the area
  from its results, the context layer and the canopy cover of the dataset.

The planner starts from the current state (`ZapCurrent`) and changes only
what the request names, so a follow-up keeps the forest type, the canopy
cover and the dates. The plan has up to three steps: show the dataset, go to
the area, chart the dataset for the area. The chart is there only when the
request asks for a chart, an analysis, numbers or data (the `analysis`
question). The frontend runs them in order,
and sets its state from them.
"""

from datetime import date
from typing import TYPE_CHECKING, Literal, Optional

import pandas as pd

from src.agent.datasets.config import DATASETS
from src.agent.datasets.dates import revise_date_range
from src.agent.datasets.tiles import get_tile_services_for_dataset
from src.agent.subagents.pick_dataset.schema import (
    DatasetOption,
    DatasetParameter,
    DatasetSelectionResult,
)
from src.api.services.zap import options as o
from src.api.services.zap.decider import Answer, Question, build_state, decide
from src.api.services.zap.models import (
    ZapAnalysis,
    ZapArea,
    ZapCurrent,
    ZapDecision,
    ZapPlan,
    ZapStep,
)
from src.api.services.zap.words import (
    Range,
    canopy_percent,
    is_map_view,
    place_search_names,
    snap_canopy,
    time_options,
    word_spans,
)
from src.shared.aoi_search import search_aois
from src.shared.logging_config import get_logger

if TYPE_CHECKING:
    from src.api.services.zap.dashboard import ZapDashboard

logger = get_logger(__name__)

CANDIDATES = 8
# A period answer below this probability leaves the dataset's own dates:
# "recent" can split between "last 12 months" and the current year.
PERIOD_THRESHOLD = 0.35

CONTEXT_LABELS = {
    "primary_forest": "Primary forest only: mature humid tropical forest, "
    "for deforestation",
    "intact_forest": "Intact forest landscapes only: large unbroken forest",
}

QUESTION_LABELS = {
    "dataset": "Dataset",
    "place": "Area words",
    "scope": "Scope",
    "analysis": "Chart",
    "period": "Time",
    "time": "Time",
    "area": "Area",
    "context": "Forest type",
    "canopy": "Canopy cover",
    "action": "Action",
    "template": "Template",
    "cloud": "Cloud cover",
    "target": "Target",
    "destination": "Destination",
    "size": "Width",
    "title": "New name",
}

CATALOG = {ds["dataset_id"]: ds for ds in DATASETS}


def _canopy_values(ds: dict) -> list[int]:
    for param in ds.get("parameters") or []:
        if param["name"] == "canopy_cover":
            return [int(v) for v in param.get("values") or []]
    return []


def _area_option(row: dict) -> str:
    return f"{row['source']}:{row['src_id']}"


def _area_label(row: dict) -> str:
    return f"{row['name']} ({row['subtype']}, {row['source']})"


async def _candidates(words: str, user_id: str) -> list[dict]:
    """The `search_aois` results for the place words. When the words find
    nothing, the cleaned form of the words (see `place_search_names`)."""
    rows: list[dict] = []
    for name in place_search_names(words):
        df = await search_aois(
            name=name, sources=None, user_id=user_id, limit=CANDIDATES
        )
        rows = df.to_dict(orient="records")
        if rows:
            break
    for row in rows:
        bbox = row.get("bbox")
        row["bbox"] = [float(v) for v in bbox] if bbox is not None else None
    return rows


async def _dataset_args(
    dataset_id: int,
    start: Optional[str],
    end: Optional[str],
    context_layer: Optional[str],
    canopy_cover: Optional[int],
) -> DatasetSelectionResult:
    """The `dataset` object that pick_dataset streams, built the same way."""
    ds = CATALOG[dataset_id]
    start, end, _ = await revise_date_range(
        start, end, dataset_id, context_layer
    )
    if start > end:
        # The period is outside the dataset: use all of its dates.
        start, end, _ = await revise_date_range(
            None, None, dataset_id, context_layer
        )
    option = DatasetOption(
        dataset_id=dataset_id,
        context_layer=context_layer,
        selected_layer=None,
        parameters=(
            [
                DatasetParameter(
                    name="canopy_cover", description="", values=[canopy_cover]
                )
            ]
            if canopy_cover is not None
            else None
        ),
        start_date=start,
        end_date=end,
        reason="",
    )
    row = pd.Series(ds)
    tile_url, context_layers, layers = get_tile_services_for_dataset(
        option, row, start, end
    )
    return DatasetSelectionResult(
        **option.model_dump(exclude={"start_date", "end_date"}),
        start_date=start,
        end_date=end,
        tile_url=tile_url or "",
        dataset_name=ds["dataset_name"],
        layers=layers,
        context_layers=context_layers,
        analytics_api_endpoint=ds.get("analytics_api_endpoint") or "",
        description=ds.get("description") or "",
        prompt_instructions=ds.get("prompt_instructions") or "",
        methodology=ds.get("methodology") or "",
        cautions=ds.get("cautions") or "",
        function_usage_notes=ds.get("function_usage_notes") or "",
        citation=ds.get("citation") or "",
        content_date=str(ds.get("content_date") or ""),
    )


def _option_label(name: str, question: Question, choice: str) -> str:
    if name == "dataset" and choice.isdigit():
        return CATALOG[int(choice)]["dataset_name"]
    label = question.options.get(choice, choice)
    return label[:77] + "..." if len(label) > 80 else label


def _decision(name: str, question: Question, answer: Answer) -> ZapDecision:
    return ZapDecision(
        question=QUESTION_LABELS[name],
        label=_option_label(name, question, answer.choice),
        probability=round(answer.probability, 3),
        source="decider",
    )


def _value_decision(
    name: str,
    label: str,
    probability: float,
    source: Literal["decider", "code"],
) -> ZapDecision:
    return ZapDecision(
        question=QUESTION_LABELS[name],
        label=label,
        probability=round(probability, 3),
        source=source,
    )


def _context_label(value: str) -> str:
    return CONTEXT_LABELS.get(value, value).split(":")[0]


def _state_lines(current: ZapCurrent, dataset_name: str) -> dict[str, str]:
    """The current map for the decider state. The time, the forest type and the
    canopy cover are only given when the client sends them."""
    lines = {
        "Dataset": dataset_name,
        "Area": current.area.name if current.area else "not set",
    }
    if current.start_date and current.end_date:
        lines["Time"] = f"{current.start_date} to {current.end_date}"
    if current.context_layer:
        lines["Forest type"] = _context_label(current.context_layer)
    if current.canopy_cover is not None:
        lines["Canopy cover"] = f"at least {current.canopy_cover}%"
    return lines


async def _kept_range(current: ZapCurrent) -> Range:
    """The dates to keep when the request names no time. When the current
    dates are all the dates of the current dataset, the user did not select
    a period: give the whole record of the next dataset."""
    if not (current.start_date and current.end_date):
        return None, None
    if current.dataset_id is not None and current.dataset_id in CATALOG:
        full_start, full_end, _ = await revise_date_range(
            None, None, current.dataset_id, current.context_layer
        )
        if (current.start_date, current.end_date) == (full_start, full_end):
            return None, None
    return current.start_date, current.end_date


def written_canopy_value(
    value: float, permitted: list[int], decisions: list[ZapDecision]
) -> tuple[int, Optional[str]]:
    """The permitted canopy cover nearest to the percent that the request
    writes out, with a code decision, and a note when it is far."""
    canopy_cover, note = snap_canopy(value, permitted)
    decisions.append(
        _value_decision(
            "canopy", f"At least {canopy_cover}% canopy cover", 1.0, "code"
        )
    )
    return canopy_cover, note


def time_question(times: dict[str, tuple[str, Range]]) -> dict[str, Question]:
    """The `time` question of decider call 1: the groups of words of the
    request that a calendar rule knows. No question when there are none."""
    if not times:
        return {}
    return {
        "time": Question(
            o.TIME_INSTRUCTIONS,
            {
                **{key: label for key, (label, _) in times.items()},
                o.KEEP: "The request names no time",
            },
        )
    }


def requested_time(
    times: dict[str, tuple[str, Range]],
    first: dict[str, Question],
    answers: dict[str, Answer],
    today: date,
) -> tuple[Optional[Range], Optional[ZapDecision]]:
    """The time of the request, and its decision. The time words that the
    decider selects give the range. Else the `period` option, when it is
    likely enough. None when the request names no time."""
    time = answers.get("time")
    if time and time.choice in times:
        return times[time.choice][1], _decision("time", first["time"], time)
    period = answers.get("period")
    if period is None:
        return None, None
    decision = _decision("period", first["period"], period)
    if period.choice == o.KEEP or period.probability < PERIOD_THRESHOLD:
        return None, decision
    return o.period_range(period.choice, today), decision


async def plan_zap(
    prompt: str,
    current: ZapCurrent,
    user_id: str,
    today: Optional[date] = None,
    dashboard: Optional["ZapDashboard"] = None,
) -> ZapPlan:
    """The plan for one request. On a dashboard page (`current.page`), the
    dashboard planner (`dashboard.py`) makes the plan; `dashboard` replaces
    the database row, for the eval and the tests."""
    today = today or date.today()
    if current.page == "dashboard":
        from src.api.services.zap.dashboard import plan_dashboard

        return await plan_dashboard(prompt, current, user_id, today, dashboard)
    current_dataset = (
        CATALOG[current.dataset_id]["dataset_name"]
        if current.dataset_id in CATALOG
        else "not set"
    )
    state = build_state(
        prompt, _state_lines(current, current_dataset), str(today)
    )
    decisions: list[ZapDecision] = []
    notes: list[str] = []

    # Decider call 1.
    times = time_options(prompt, today)
    first = {
        "dataset": Question(
            o.DATASET_INSTRUCTIONS,
            {
                **{str(i): card for i, card in o.DATASET_CARDS.items()},
                o.KEEP: f"Keep the current dataset ({current_dataset})",
            },
        ),
        "place": Question(
            o.PLACE_INSTRUCTIONS,
            {
                **{span: span for span in word_spans(prompt)},
                o.KEEP: "The request names no area",
            },
        ),
        "scope": Question(o.SCOPE_INSTRUCTIONS, o.SCOPES),
        "analysis": Question(o.ANALYSIS_INSTRUCTIONS, o.ANALYSIS),
        "period": Question(
            o.PERIOD_INSTRUCTIONS,
            {
                **o.period_options(today),
                o.KEEP: "The request names no time",
            },
        ),
        **time_question(times),
    }
    answers = await decide(state, first)

    for name in ("dataset", "scope", "analysis"):
        if name in answers:
            decisions.append(_decision(name, first[name], answers[name]))

    dataset_answer = answers.get("dataset")
    new_dataset = (
        int(dataset_answer.choice)
        if dataset_answer and dataset_answer.choice.isdigit()
        else None
    )
    dataset_id = new_dataset or (
        current.dataset_id if current.dataset_id in o.DATASET_CARDS else None
    )

    # The place words. "Here" or "this area" is the area of the map.
    words = answers["place"].choice if "place" in answers else o.KEEP
    if "place" in answers:
        decisions.append(_decision("place", first["place"], answers["place"]))
    if words != o.KEEP and is_map_view(words):
        words = o.KEEP

    scope = answers["scope"].choice if "scope" in answers else "single"
    if scope != "single":
        notes.append(
            "Zap shows one area at a time. Ask the assistant to compare areas "
            "or rank the parts of an area."
        )
        words = o.KEEP

    requested, time_decision = requested_time(times, first, answers, today)
    if time_decision:
        decisions.append(time_decision)
    time_named = requested is not None
    start, end = (
        requested if requested is not None else await _kept_range(current)
    )

    # Decider call 2: the area, and the options of the dataset.
    second: dict[str, Question] = {}
    candidates: list[dict] = []
    if words != o.KEEP:
        candidates = await _candidates(words, user_id)
        if candidates:
            second["area"] = Question(
                o.AREA_INSTRUCTIONS,
                {
                    **{_area_option(r): _area_label(r) for r in candidates},
                    o.NONE: "None of these areas",
                },
            )
        else:
            notes.append(f"No area found for '{words}'.")
    ds = CATALOG.get(dataset_id) if dataset_id else None
    layers = [
        layer["value"] for layer in (ds or {}).get("context_layers") or []
    ]
    kept_context = (
        current.context_layer if current.context_layer in layers else None
    )
    if layers:
        context_options = {
            value: CONTEXT_LABELS.get(value, value) for value in layers
        }
        if kept_context:
            context_options[o.KEEP] = (
                "The request names no forest type: keep the current one "
                f"({_context_label(kept_context)})"
            )
        context_options[o.NONE] = "All tree cover, no forest type filter"
        second["context"] = Question(
            o.CONTEXT_KEEP_INSTRUCTIONS
            if kept_context
            else o.CONTEXT_INSTRUCTIONS,
            context_options,
        )
    canopy_values = _canopy_values(ds) if ds else []
    kept_canopy = (
        current.canopy_cover
        if canopy_values and current.canopy_cover is not None
        else None
    )
    if kept_canopy is not None and kept_canopy not in canopy_values:
        kept_canopy, _ = snap_canopy(kept_canopy, canopy_values)
    written_canopy = canopy_percent(prompt) if canopy_values else None
    if canopy_values and written_canopy is None:
        second["canopy"] = Question(
            o.CANOPY_INSTRUCTIONS,
            {
                **{
                    str(v): f"At least {v}% canopy cover"
                    for v in canopy_values
                },
                o.NONE: "No threshold named (keep the current one)",
            },
        )
    later = await decide(state, second) if second else {}
    later = {k: v for k, v in later.items() if k in second}
    for name, answer in later.items():
        decisions.append(_decision(name, second[name], answer))

    area: Optional[ZapArea] = None
    if "area" in later and later["area"].choice != o.NONE:
        row = next(
            r for r in candidates if _area_option(r) == later["area"].choice
        )
        area = ZapArea(
            name=row["name"],
            source=row["source"],
            src_id=str(row["src_id"]),
            subtype=row.get("subtype"),
            bbox=row.get("bbox"),
        )
    elif "area" in later:
        notes.append(f"None of the areas found for '{words}' fits.")

    context_layer: Optional[str] = None
    if "context" in later:
        choice = later["context"].choice
        if choice == o.KEEP:
            context_layer = kept_context
        elif choice != o.NONE:
            context_layer = choice

    canopy_cover: Optional[int] = kept_canopy
    if written_canopy is not None:
        canopy_cover, note = written_canopy_value(
            written_canopy, canopy_values, decisions
        )
        if note:
            notes.append(note)
    elif "canopy" in later and later["canopy"].choice.isdigit():
        canopy_cover = int(later["canopy"].choice)

    # The steps.
    steps: list[ZapStep] = []
    current_layers = [
        layer["value"]
        for layer in (CATALOG.get(current.dataset_id) or {}).get(
            "context_layers"
        )
        or []
    ]
    current_context = (
        current.context_layer
        if current.context_layer in current_layers
        else None
    )
    dataset_step = dataset_id is not None and (
        dataset_id != current.dataset_id
        or time_named
        or context_layer != current_context
        or canopy_cover != current.canopy_cover
    )
    result: Optional[DatasetSelectionResult] = None
    dates = ("", "")
    if dataset_id is not None:
        result = await _dataset_args(
            dataset_id, start, end, context_layer, canopy_cover
        )
        # _dataset_args always sets both dates.
        dates = (str(result.start_date), str(result.end_date))
    if dataset_step and result:
        detail = [f"{dates[0][:4]}–{dates[1][:4]}"]
        if context_layer:
            detail.append(context_layer.replace("_", " "))
        if canopy_cover is not None:
            detail.append(f"≥{canopy_cover}% canopy")
        steps.append(
            ZapStep(
                kind="dataset",
                title=f"Show {result.dataset_name}",
                detail=" · ".join(detail),
                args=result.model_dump(),
            )
        )
    if area:
        steps.append(
            ZapStep(
                kind="area",
                title=f"Go to {area.name}",
                detail=f"{area.subtype or ''} · {area.source}".strip(" ·"),
                args=area.model_dump(),
            )
        )
    # A chart only when the request asks for one, or for numbers or data:
    # a chart is the only way zap shows data.
    asks_analysis = (
        "analysis" in answers and answers["analysis"].choice == "yes"
    )
    analysis_area = area or current.area
    if asks_analysis and result and dataset_id is not None and analysis_area:
        analysis = ZapAnalysis(
            dataset_id=dataset_id,
            dataset_name=result.dataset_name,
            area=analysis_area,
            start_date=dates[0],
            end_date=dates[1],
            context_layer=context_layer,
            canopy_cover=canopy_cover,
        )
        steps.append(
            ZapStep(
                kind="analysis",
                title=f"Chart {result.dataset_name}",
                detail=f"for {analysis_area.name}",
                args=analysis.model_dump(),
            )
        )

    return ZapPlan(steps=steps, decisions=decisions, notes=notes)
