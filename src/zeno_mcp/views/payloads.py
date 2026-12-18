"""The ``view`` key of each tool result: the result in the shape its view
draws (``src/zeno_mcp/views/*.js``).

The views came from wri/project-zeno#873, where the tools returned these
shapes themselves. Here the tools return the display payload of the agent
(``aoi_selection``, ``dataset``, ``statistics``, ``charts_data``), so these
functions convert it. The agent drops ``view`` before it stores the
artifact; an MCP Apps host gives it to the view.
"""

from datetime import datetime, timezone
from typing import Any, Optional

from src.agent.datasets.config import catalog_entry
from src.agent.datasets.curated_only import is_curated_only
from src.agent.datasets.palette import get_dataset_palette
from src.agent.selection_refs import format_aoi_ref
from src.api.services.charts.base import column_to_rows

# The most rows a data view or a chart of a view gets. The view shows a table
# and a chart; the full result stays at the analytics URL.
MAX_VIEW_ROWS = 500

# Catalog fields of the dataset detail view.
_DETAIL_FIELDS = (
    "description",
    "content_date",
    "geographic_coverage",
    "resolution",
    "update_frequency",
    "cautions",
    "methodology",
    "presentation_instructions",
    "code_instructions",
    "citation",
    "license",
)


def _text(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def view_area(aoi: dict) -> dict:
    return {
        "name": aoi.get("name"),
        "source": aoi.get("source"),
        "subtype": aoi.get("subtype"),
        "aoi_id": format_aoi_ref(aoi),
    }


def areas_view(update: dict) -> dict:
    """``pick_aoi``: the selected areas, or the candidates to pick from."""
    nudge = update.get("nudge") or {}
    if nudge.get("type") == "aoi_choice":
        return {
            "selection_name": None,
            "areas": [],
            "candidates": [view_area(a) for a in nudge.get("data") or []],
            "options": list(nudge.get("options") or []),
        }
    selection = update.get("aoi_selection") or {}
    return {
        "selection_name": selection.get("name"),
        "areas": [view_area(a) for a in selection.get("aois") or []],
    }


def _colors(dataset_id: Optional[int]) -> Optional[dict]:
    palette = (
        get_dataset_palette(dataset_id) if dataset_id is not None else None
    )
    if not palette:
        return None
    return {
        "categories": [dict(c) for c in palette["categories"]],
        "series_color": palette["series_color"],
        "divergent_colors": (
            dict(palette["divergent_colors"])
            if palette["divergent_colors"]
            else None
        ),
    }


def dataset_summary(dataset: dict) -> dict:
    entry = catalog_entry(dataset.get("dataset_id")) or {}
    return {
        "dataset_id": dataset.get("dataset_id"),
        "dataset_name": dataset.get("dataset_name")
        or entry.get("dataset_name"),
        "card": _text(
            entry.get("selection_card") or entry.get("selection_hints")
        ),
        "start_date": entry.get("start_date"),
        "end_date": entry.get("end_date"),
        "context_layers": [
            layer["value"] for layer in entry.get("context_layers") or []
        ],
        "parameters": [p["name"] for p in entry.get("parameters") or []],
    }


def dataset_detail(dataset: dict) -> dict:
    """The catalog entry of the picked dataset, with the picked options."""
    entry = catalog_entry(dataset.get("dataset_id")) or {}
    return {
        **dataset_summary(dataset),
        **{key: _text(entry.get(key)) for key in _DETAIL_FIELDS},
        "context_layers": [
            {
                "value": layer["value"],
                "description": _text(layer.get("description")),
            }
            for layer in entry.get("context_layers") or []
        ],
        "parameters": [
            {
                "name": p["name"],
                "description": _text(p.get("description")),
                "values": list(p.get("values") or []),
            }
            for p in entry.get("parameters") or []
        ],
        "colors": _colors(dataset.get("dataset_id")),
        "selected_context_layer": dataset.get("context_layer"),
        "selected_start_date": dataset.get("start_date"),
        "selected_end_date": dataset.get("end_date"),
    }


def datasets_view(update: dict) -> dict:
    """``pick_dataset``: the picked dataset, and the alternatives of a
    ``dataset_choice`` nudge as cards; a click posts the option to the chat."""
    nudge = update.get("nudge") or {}
    choices = None
    if nudge.get("type") == "dataset_choice":
        datasets = nudge.get("data") or []
        choices = {
            "question": nudge.get("question"),
            "datasets": [dataset_summary(ds) for ds in datasets],
            "options": list(nudge.get("options") or []),
        }
    dataset = update.get("dataset")
    if not dataset:
        return choices or {"datasets": []}
    return {**dataset_detail(dataset), "choices": choices}


def _pull_areas(statistics: dict) -> list[dict]:
    names = statistics.get("aoi_names") or []
    ids = statistics.get("aoi_ids") or []
    sources = statistics.get("aoi_sources") or []
    return [
        {
            "name": name,
            "aoi_id": format_aoi_ref({"source": source, "src_id": src_id}),
        }
        for name, src_id, source in zip(names, ids, sources)
    ]


def data_view(
    statistics: dict, raw: Optional[dict], date_range_clamped: bool = False
) -> dict:
    """``pull_data``: the rows of the pull (``raw``, one list per column),
    its areas, dates and options.

    A curated-only dataset sends no rows (``withheld``): no model may read
    its values (``src/agent/datasets/curated_only.py``)."""
    withheld = is_curated_only(statistics.get("dataset_id"))
    rows = [] if withheld or not isinstance(raw, dict) else column_to_rows(raw)
    return {
        "dataset_name": statistics.get("dataset_name"),
        "withheld": withheld,
        "row_count": len(rows),
        "rows": rows[:MAX_VIEW_ROWS],
        "rows_truncated": len(rows) > MAX_VIEW_ROWS,
        "areas": _pull_areas(statistics),
        "start_date": statistics.get("start_date"),
        "end_date": statistics.get("end_date"),
        "context_layer": statistics.get("context_layer"),
        "canopy_cover": statistics.get("canopy_cover"),
        "date_range_clamped": date_range_clamped,
        "source_url": statistics.get("source_url"),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }


def view_chart(chart: dict, withheld: bool = False) -> dict:
    """A chart of ``charts_data`` (the frontend's camelCase) in the spec of
    the views' chart code (snake_case), with at most ``MAX_VIEW_ROWS``
    rows, or none when ``withheld``."""
    rows = [] if withheld else (chart.get("data") or [])[:MAX_VIEW_ROWS]
    return {
        "title": chart.get("title"),
        "chart_type": chart.get("type"),
        "chart_data": rows,
        "x_axis": chart.get("xAxis"),
        "y_axis": chart.get("yAxis"),
        "color_field": chart.get("colorField"),
        "stack_field": chart.get("stackField"),
        "group_field": chart.get("groupField"),
        "series_fields": chart.get("seriesFields") or [],
        "color_map": chart.get("colorMap") or {},
        "series_color": chart.get("seriesColor"),
        "divergent_colors": chart.get("divergentColors"),
    }


def charts_view(update: dict, pull: Optional[dict] = None) -> dict:
    """``generate_insights``: the charts of the insight, with the pull they
    come from. Curated charts have no code; a model-written chart has.

    A curated-only dataset sends no chart rows (``withheld``)."""
    pull = pull or {}
    withheld = is_curated_only(pull.get("dataset_id"))
    return {
        "dataset_name": pull.get("dataset_name"),
        "withheld": withheld,
        "insight": update.get("insight"),
        "curated": not update.get("codeact_parts"),
        "charts": [
            view_chart(chart, withheld)
            for chart in update.get("charts_data") or []
        ],
        "areas": _pull_areas(pull),
        "start_date": pull.get("start_date"),
        "end_date": pull.get("end_date"),
        "context_layer": pull.get("context_layer"),
        "canopy_cover": pull.get("canopy_cover"),
        "source_url": pull.get("source_url"),
    }
