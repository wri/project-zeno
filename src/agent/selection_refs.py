"""Text references to an AOI and to a dataset selection.

A tool that selects returns a reference. A tool that uses a selection takes
the reference as an argument. The model copies the reference from one tool
message to the next tool call, so no tool reads the selection from the
agent state.

- AOI reference: ``<source>:<src_id>``, for example ``gadm:BRA.14_1``. The
  ``src_id`` can hold a colon, so the parser splits on the first colon only.
- Dataset reference: ``<dataset_id>`` and optional ``;key=value`` parts, for
  example ``4;context_layer=primary_forest;canopy_cover=30``. A key is
  ``context_layer``, ``layer`` (the map layer of a dataset with more than
  one) or the name of a dataset parameter. Several values of one parameter
  are separated with commas.

The parsers are strict. A bad part gives a ``SelectionRefError`` that names
it, so that the model can correct the call.
"""

from typing import Any, Iterable, Optional

from sqlalchemy import text

from src.agent.datasets.config import catalog_entry, catalog_layers
from src.shared.database import get_connection_from_pool
from src.shared.geocoding_helpers import VALID_AOI_SOURCES
from src.shared.request_context import current_user_id

# The keys of a dataset reference that are not dataset parameters.
CONTEXT_LAYER_KEY = "context_layer"
LAYER_KEY = "layer"


class SelectionRefError(ValueError):
    """A reference that does not parse or does not resolve."""


# --- AOI references ---------------------------------------------------------


def format_aoi_ref(aoi: dict) -> str:
    return f"{aoi['source']}:{aoi['src_id']}"


def parse_aoi_ref(ref: str) -> tuple[str, str]:
    source, sep, src_id = (ref or "").strip().partition(":")
    if not sep or not source or not src_id:
        raise SelectionRefError(
            f"AOI id '{ref}' is not in the form <source>:<src_id>, "
            "for example gadm:BRA.14_1."
        )
    if source not in VALID_AOI_SOURCES:
        raise SelectionRefError(
            f"AOI id '{ref}' has an unknown source '{source}'. Valid "
            f"sources: {', '.join(sorted(VALID_AOI_SOURCES))}."
        )
    return source, src_id


async def _custom_ids_of_user(src_ids: Iterable[str], user_id: str) -> set:
    ids = sorted(set(src_ids))
    if not ids:
        return set()
    query = text(
        "SELECT CAST(id AS TEXT) FROM custom_areas "
        "WHERE CAST(id AS TEXT) = ANY(:ids) AND user_id = :user_id"
    )
    async with get_connection_from_pool() as conn:
        result = await conn.execute(query, {"ids": ids, "user_id": user_id})
        return {row[0] for row in result.fetchall()}


async def resolve_aois(refs: list[str]) -> list[dict]:
    """The AOIs of ``refs``, in the order of ``refs``, in the shape of an
    ``aoi_selection.aois`` entry (``source``, ``src_id``, ``name``,
    ``subtype``, ``bbox``).

    A custom area must belong to the current user.
    """
    if not refs:
        raise SelectionRefError("No AOI ids given.")
    pairs = [parse_aoi_ref(ref) for ref in refs]
    query = text(
        "SELECT source, source_id, name, subtype, bbox FROM aois "
        "WHERE source = ANY(:sources) AND source_id = ANY(:src_ids) "
        "AND NOT is_deprecated"
    )
    async with get_connection_from_pool() as conn:
        result = await conn.execute(
            query,
            {
                "sources": sorted({source for source, _ in pairs}),
                "src_ids": sorted({src_id for _, src_id in pairs}),
            },
        )
        rows = {
            (source, src_id): (name, subtype, bbox)
            for source, src_id, name, subtype, bbox in result.fetchall()
        }

    custom = [src_id for source, src_id in pairs if source == "custom"]
    if custom:
        user_id = current_user_id()
        owned = (
            await _custom_ids_of_user(custom, user_id) if user_id else set()
        )
    else:
        owned = set()

    missing = []
    aois = []
    for source, src_id in pairs:
        row = rows.get((source, src_id))
        if row is None or (source == "custom" and src_id not in owned):
            missing.append(f"{source}:{src_id}")
            continue
        name, subtype, bbox = row
        aois.append(
            {
                "source": source,
                "src_id": src_id,
                "name": name,
                "subtype": subtype,
                "bbox": list(bbox) if bbox else [-180.0, -90.0, 180.0, 90.0],
            }
        )
    if missing:
        raise SelectionRefError(
            f"Unknown AOI id(s): {', '.join(missing)}. Use the AOI ids that "
            "pick_aoi returned, or call pick_aoi again."
        )
    return aois


# --- Dataset references -----------------------------------------------------


def _catalog_entry(dataset_id: int) -> dict:
    entry = catalog_entry(dataset_id)
    if entry is None:
        raise SelectionRefError(f"Unknown dataset id {dataset_id}.")
    return entry


def format_dataset_ref(selection: dict) -> str:
    """The reference of a dataset selection: a ``pick_dataset`` result or
    a dict with the same keys."""
    parts = [str(selection["dataset_id"])]
    if selection.get("context_layer"):
        parts.append(f"{CONTEXT_LAYER_KEY}={selection['context_layer']}")
    if selection.get("selected_layer"):
        parts.append(f"{LAYER_KEY}={selection['selected_layer']}")
    for parameter in selection.get("parameters") or []:
        values = ",".join(str(v) for v in parameter["values"])
        parts.append(f"{parameter['name']}={values}")
    return ";".join(parts)


def _match_values(raw: str, allowed: list[Any], name: str, ref: str) -> list:
    """Map the text values of a parameter to the catalog's typed values."""
    by_text = {str(value): value for value in allowed}
    values = []
    for token in raw.split(","):
        token = token.strip()
        if token not in by_text:
            raise SelectionRefError(
                f"Dataset reference '{ref}': '{token}' is not a valid value "
                f"of {name}. Valid values: "
                f"{', '.join(str(v) for v in allowed)}."
            )
        values.append(by_text[token])
    return values


def parse_dataset_ref(ref: str) -> dict:
    """The selection of ``ref``: ``dataset_id``, ``context_layer``,
    ``selected_layer`` and ``parameters`` (as ``pick_dataset`` sets them),
    and the catalog's ``dataset_name``."""
    head, *parts = [p.strip() for p in (ref or "").strip().split(";")]
    try:
        dataset_id = int(head)
    except ValueError:
        raise SelectionRefError(
            f"Dataset reference '{ref}' does not start with a dataset id."
        ) from None
    entry = _catalog_entry(dataset_id)
    context_layers = [
        layer["value"] for layer in entry.get("context_layers") or []
    ]
    map_layers = [layer["name"] for layer in catalog_layers(dataset_id)]
    parameters_by_name = {
        parameter["name"]: parameter
        for parameter in entry.get("parameters") or []
    }

    selection: dict[str, Any] = {
        "dataset_id": dataset_id,
        "context_layer": None,
        "selected_layer": None,
        "parameters": None,
    }
    parameters = []
    for part in parts:
        if not part:
            continue
        key, sep, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not value:
            raise SelectionRefError(
                f"Dataset reference '{ref}': '{part}' is not key=value."
            )
        if key == CONTEXT_LAYER_KEY:
            if value not in context_layers:
                raise SelectionRefError(
                    f"Dataset reference '{ref}': '{value}' is not a context "
                    f"layer of {entry['dataset_name']}. Valid: "
                    f"{', '.join(context_layers) or 'none'}."
                )
            selection["context_layer"] = value
        elif key == LAYER_KEY:
            if value not in map_layers:
                raise SelectionRefError(
                    f"Dataset reference '{ref}': '{value}' is not a map "
                    f"layer of {entry['dataset_name']}. Valid: "
                    f"{', '.join(map_layers) or 'none'}."
                )
            selection["selected_layer"] = value
        elif key in parameters_by_name:
            parameter = parameters_by_name[key]
            parameters.append(
                {
                    "name": key,
                    "description": parameter.get("description", ""),
                    "values": _match_values(
                        value, parameter.get("values") or [], key, ref
                    ),
                }
            )
        else:
            valid = [CONTEXT_LAYER_KEY, LAYER_KEY, *parameters_by_name]
            raise SelectionRefError(
                f"Dataset reference '{ref}': unknown key '{key}'. Valid "
                f"keys: {', '.join(valid)}."
            )
    selection["parameters"] = parameters or None
    selection["dataset_name"] = entry["dataset_name"]
    return selection


def dataset_ref_or_none(selection: Optional[dict]) -> Optional[str]:
    """The reference of a dataset in state, or None when there is none."""
    if not selection or selection.get("dataset_id") is None:
        return None
    return format_dataset_ref(selection)
