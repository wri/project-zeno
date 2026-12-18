"""Turn the raw result of an analytics pull into the table the analysis reads.

Two places run these steps: the agent (``prepare_dataframes`` in
``src/agent/subagents/analyst/tool.py``) and the code sandbox, where
``load_pull`` fetches a pull itself. The sandbox setup cell runs the source
text of this module, so the two tables are always the same.

Keep this module self-contained: import only the standard library and
pandas, and do not use ``from __future__`` (the source runs in a notebook
cell).
"""

from typing import Any, Optional

import pandas as pd

# Land GHG Monitoring System (LGMS) returns a per-section result (vegetation,
# mineral_soil, organic_soil, agriculture). Merge it into one flat table with
# unified `category` / `class` dimensions so it flows through the normal
# analysis pipeline as a single table.
LGMS_SECTION_CATEGORY = {
    "vegetation": "vegetation",
    "mineral_soil": "soil",
    "organic_soil": "soil",
    "agriculture": "agriculture",
}
LGMS_MERGED_COLUMNS = [
    "aoi_id",
    "aoi_type",
    "category",
    "class",
    "year",
    "gross_emissions_MgCO2e",
    "gross_removals_MgCO2",
    "net_flux_MgCO2e",
    "area_ha",
]
LGMS_METRIC_COLUMNS = (
    "gross_emissions_MgCO2e",
    "gross_removals_MgCO2",
    "net_flux_MgCO2e",
    "area_ha",
)


def _lgms_row_class(section_name: str, row: dict) -> Any:
    """The merged `class` value: the vegetation land-state verbatim, the
    crop/livestock category for agriculture, or the section name itself for
    soil ('mineral_soil'/'organic_soil' — already the exact class name)."""
    if section_name == "vegetation":
        return row.get("land_state_class")
    if section_name == "agriculture":
        return row.get("category")
    if section_name in ("mineral_soil", "organic_soil"):
        return section_name
    return None


def merge_lgms_sections(raw_data: dict) -> dict:
    """Flatten LGMS's per-section result (vegetation, mineral_soil,
    organic_soil, agriculture) into one column-oriented table with unified
    `category` / `class` columns; metrics absent from a section are filled with
    None. Applied wherever the LGMS result is read (see LAND_GHG_INVENTORY_ID
    checks in the handler's process-response and the analyst's re-fetch)."""
    merged: dict[str, list] = {col: [] for col in LGMS_MERGED_COLUMNS}
    for section_name, columns in raw_data.items():
        keys = list(columns)
        count = len(columns[keys[0]]) if keys else 0
        for i in range(count):
            row = {key: columns[key][i] for key in keys}
            merged["aoi_id"].append(row.get("aoi_id"))
            merged["aoi_type"].append(row.get("aoi_type"))
            merged["category"].append(
                LGMS_SECTION_CATEGORY.get(section_name, section_name)
            )
            merged["class"].append(_lgms_row_class(section_name, row))
            merged["year"].append(row.get("year"))
            for metric in LGMS_METRIC_COLUMNS:
                merged[metric].append(row.get(metric))
    return merged


def enrich_pull(
    raw: dict, names: Optional[dict] = None, lgms: bool = False
) -> dict:
    """Merge the LGMS sections and add the area names to a fetched result.

    The analytics API result has area IDs only. ``names`` maps each
    ``aoi_id`` to its name; an ID with no name keeps the ID.
    """
    if lgms:
        raw = merge_lgms_sections(raw)
    if names and "aoi_id" in raw:
        raw["name"] = [names.get(i, i) for i in raw["aoi_id"]]
    return raw


def pull_table(raw: dict) -> pd.DataFrame:
    """The result as a DataFrame, without the columns that have one value.

    A table with one row keeps all its columns.
    """
    df = pd.DataFrame(raw)
    if len(df) > 1:
        df = df.drop(columns=df.columns[df.nunique() == 1])
    return df
