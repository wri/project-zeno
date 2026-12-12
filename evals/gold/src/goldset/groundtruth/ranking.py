"""The areas of a case ranked by their ground-truth figure.

A case with ``top_areas: N`` asks which areas lead, so its expected text names
the N areas with the largest figure, filled in at run time. ``aoi_names``
gives each of the case's ``aoi_ids`` its name, in the same order.
"""

from __future__ import annotations

from typing import Any

from goldset.groundtruth.request import normalise_aoi_id
from goldset.groundtruth.selector import Selector, SelectorError, apply_selector


def area_result(result: dict[str, Any], aoi_id: str) -> dict[str, list[Any]]:
    """The response's rows for one area, still column-oriented."""
    keep = [index for index, value in enumerate(result["aoi_id"]) if value == aoi_id]
    columns = {}
    for column, values in result.items():
        if isinstance(values, list):
            columns[column] = [values[index] for index in keep]
    return columns


def area_figure(selector: Selector, result: dict[str, Any], aoi_id: str) -> float:
    """An area with no matching rows has nothing to rank, so it counts as 0."""
    try:
        return apply_selector(selector, area_result(result, aoi_id))
    except SelectorError:
        return 0.0


class TopAreas:
    """``{top_areas}``: the names of the leading areas, largest first."""

    def derive(
        self, case: Any, selector: Selector, result: dict[str, Any]
    ) -> dict[str, str]:
        count = case.expected.get("top_areas")
        if not count:
            return {}
        ids = [part.strip() for part in case.expected["aoi_ids"].split(";")]
        names = [part.strip() for part in case.expected["aoi_names"].split(";")]
        if len(ids) != len(names):
            raise SelectorError("aoi_names must name each of the aoi_ids, in order")
        figures = {
            name: area_figure(selector, result, normalise_aoi_id(aoi_id, "admin"))
            for aoi_id, name in zip(ids, names)
        }
        ranked = sorted(figures, key=figures.get, reverse=True)
        return {"top_areas": " and ".join(ranked[: int(count)])}
