"""Output-bucket checks, all deterministic.

``chart_well_formed`` needs no expectation: it fails a chart whose data is empty
or whose axis or series fields name keys absent from the data, since that renders badly
whatever the analysis computed. It overlaps ``chart_integrity`` on purpose: a
broken *spec* is an Output failure, a mis-joined *dataset* under a plausible
spec is an Analysis failure, and the two reasons read differently.

``chart_type_match`` compares the first chart's type with the case's
``chart_type`` expectation (``;``-separated alternatives).

``chart_route_match`` compares who drew the chart with the case's
``chart_route`` expectation: ``codeact`` for a chart from generated code,
``curated`` for a standard chart that no model wrote.
"""

from __future__ import annotations

from typing import Any

CHART_ROUTES = ("codeact", "curated")


def evaluate_chart_well_formed(agent_state: dict[str, Any]) -> dict[str, Any]:
    charts = agent_state.get("charts_data") or []
    result: dict[str, Any] = {
        "chart_well_formed_score": None,
        "chart_well_formed_reason": None,
        "actual_max_pie_slices": None,
    }
    if not charts:
        return result

    problems = []
    max_pie_slices = 0
    for index, chart in enumerate(charts):
        if not isinstance(chart, dict):
            problems.append(f"chart {index}: not an object")
            continue
        label = f"chart {index} ({chart.get('type', '?')})"
        data = chart.get("data")
        records = (
            [row for row in data if isinstance(row, dict)]
            if isinstance(data, list)
            else []
        )
        if not records:
            problems.append(f"{label}: empty data")
            continue
        keys = {key for record in records for key in record}
        series = chart.get("seriesFields")
        series = (
            [f for f in series if isinstance(f, str) and f]
            if isinstance(series, list)
            else []
        )
        # With series fields, the series name the bars and yAxis is only the
        # axis title (the curated alerts chart: yAxis "area_ha", one column
        # per confidence tier). Check the series instead.
        axes = ("xAxis",) if series else ("xAxis", "yAxis")
        for axis in axes:
            field = chart.get(axis)
            if isinstance(field, str) and field and field not in keys:
                problems.append(
                    f"{label}: {axis} references field {field!r} absent from data"
                )
        for field in series:
            if field not in keys:
                problems.append(
                    f"{label}: seriesFields references field {field!r} absent from data"
                )
        if chart.get("type") == "pie":
            max_pie_slices = max(max_pie_slices, len(records))

    result["chart_well_formed_score"] = 0.0 if problems else 1.0
    if problems:
        result["chart_well_formed_reason"] = "; ".join(problems)
    if max_pie_slices:
        # info-only for now: surfaced for triage, thresholded later if noisy
        result["actual_max_pie_slices"] = max_pie_slices
    return result


def evaluate_chart_type(
    agent_state: dict[str, Any], expected_chart_type: str
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "chart_type_match_score": None,
        "actual_chart_type": None,
    }
    if not expected_chart_type:
        return result

    charts = agent_state.get("charts_data") or []
    first = charts[0] if charts and isinstance(charts[0], dict) else None
    actual = str(first.get("type", "")) if first is not None else ""
    result["actual_chart_type"] = actual or None
    if not actual:
        # a chart-type expectation implies a chart; none is a failure
        result["chart_type_match_score"] = 0.0
        return result
    alternatives = {
        alt.strip().lower() for alt in expected_chart_type.split(";") if alt.strip()
    }
    result["chart_type_match_score"] = 1.0 if actual.lower() in alternatives else 0.0
    return result


def evaluate_chart_route(
    agent_state: dict[str, Any], expected_chart_route: str
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "chart_route_match_score": None,
        "actual_chart_route": None,
    }
    if not expected_chart_route:
        return result
    if agent_state.get("charts_data"):
        result["actual_chart_route"] = (
            "codeact" if agent_state.get("codeact_parts") else "curated"
        )
    # a route expectation implies a chart; none is a failure
    result["chart_route_match_score"] = (
        1.0 if result["actual_chart_route"] == expected_chart_route else 0.0
    )
    return result
