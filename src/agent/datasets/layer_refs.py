"""Public layer keys, their controls, and the resolver for layer references.

A layer reference is a public key and its parameters, for example
``{"key": "tcl", "params": {"canopy": 30, "years": [2018, 2022]}}``. The
frontend keeps references in its store and in the URL. It never builds tile
URLs itself: it sends references to ``POST /api/layers/resolve``, which calls
``get_tile_services_for_dataset``, the same function that ``pick_dataset``
uses. So the user and the agent get the same tiles for the same reference.

Each catalog dataset with a map layer has a ``layer_key`` in its YAML. It can
also have ``layer_key_aliases``: old keys that still resolve after a rename.
A key is permanent and is never given to a different layer.

The controls of a layer follow the rules in ``tiles.py``. The dataset ids
that take years, a year, dates or a canopy threshold come from the same
constants, so the two modules cannot disagree.
"""

import re
from datetime import date
from types import SimpleNamespace
from typing import Any, Literal, Optional, Union

import pandas as pd
from pydantic import BaseModel

from src.agent.datasets.config import DATASETS, catalog_layers
from src.agent.datasets.dates import revise_date_range
from src.agent.datasets.handlers.analytics_handler import (
    DEFAULT_CANOPY_COVER,
    FOREST_CARBON_FLUX_ID,
    GRASSLANDS_ID,
    INTEGRATED_ALERTS_ID,
    LAND_COVER_CHANGE_ID,
    NATURAL_FOREST_DEFAULT_CANOPY_COVER,
    TREE_COVER_ID,
    TREE_COVER_LOSS_BY_DRIVER_ID,
    TREE_COVER_LOSS_BY_FIRES_ID,
    TREE_COVER_LOSS_ID,
)
from src.agent.datasets.tiles import get_tile_services_for_dataset
from src.shared.config import SharedSettings
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

LAYER_KEY_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# The same id lists as the branches in get_tile_services_for_dataset.
CANOPY_DATASET_IDS = frozenset(
    {
        TREE_COVER_LOSS_ID,
        TREE_COVER_ID,
        TREE_COVER_LOSS_BY_DRIVER_ID,
        TREE_COVER_LOSS_BY_FIRES_ID,
        FOREST_CARBON_FLUX_ID,
    }
)
YEARS_DATASET_IDS = frozenset(
    {TREE_COVER_LOSS_ID, TREE_COVER_LOSS_BY_FIRES_ID}
)
YEAR_DATASET_IDS = frozenset({LAND_COVER_CHANGE_ID, GRASSLANDS_ID})
DATES_DATASET_IDS = frozenset({INTEGRATED_ALERTS_ID})

NATURAL_FOREST = "natural_forest"

# View layers have no dataset: the map shows them, but no analysis reads
# them. Their tiles are the context layers of tree cover loss, so the two
# cannot drift apart. The frontend cards 100 and 101 show the same layers.
VIEW_LAYERS = {
    "primary-forest": (
        "Primary Forests",
        TREE_COVER_LOSS_ID,
        "primary_forest",
    ),
    "intact-forest": (
        "Intact Forest Landscapes",
        TREE_COVER_LOSS_ID,
        "intact_forest",
    ),
}

ControlType = Literal["year_range", "year", "date_range", "choice"]
ControlValue = Union[int, str, list[int], list[str], None]


class LayerControl(BaseModel):
    """One parameter of a layer, by its public name."""

    name: str
    type: ControlType
    default: ControlValue = None
    # The allowed values of a "choice" control.
    values: Optional[list[Union[int, str]]] = None
    # The bounds of a year or date control: years as integers, dates as ISO
    # text. A context layer (``within``) can narrow them further.
    min: Optional[Union[int, str]] = None
    max: Optional[Union[int, str]] = None
    # A default that depends on the context layer, for example canopy 10
    # within natural forest.
    defaults_by_within: Optional[dict[str, Union[int, str]]] = None


class SubLayer(BaseModel):
    name: str
    title: Optional[str] = None
    description: Optional[str] = None


class LayerRegistryEntry(BaseModel):
    key: str
    aliases: list[str] = []
    kind: Literal["dataset", "view"]
    name: str
    dataset_id: Optional[int] = None
    controls: list[LayerControl] = []
    sub_layers: list[SubLayer] = []


class LayerRef(BaseModel):
    key: str
    params: dict[str, Any] = {}


class TileLayer(BaseModel):
    name: str
    tile_url: str
    title: Optional[str] = None
    description: Optional[str] = None


class ResolvedLayer(BaseModel):
    # The canonical key. It differs from the request when the request used
    # an alias, so the frontend can write the canonical key back to the URL.
    key: str
    resolved: Literal[True] = True
    name: str
    dataset_id: Optional[int] = None
    # Every control's effective value, defaults included. A clamped range
    # shows here with its clamped value.
    params: dict[str, Any]
    defaults: dict[str, Any]
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    # The primary layers, drawn in this order.
    layers: list[TileLayer]
    # The context layer chosen with ``within``.
    context_layer: Optional[TileLayer] = None
    # The canopy density overlay of the tree cover loss family.
    canopy_overlay: Optional[TileLayer] = None


UnresolvedReason = Literal["unknown_key", "invalid_params"]


class UnresolvedLayer(BaseModel):
    key: str
    resolved: Literal[False] = False
    reason: UnresolvedReason
    detail: str


class _InvalidParams(ValueError):
    pass


def _has_map_layer(dataset: dict) -> bool:
    return bool(dataset.get("tile_url")) or bool(dataset.get("layers"))


def _build_key_index() -> dict[str, tuple[str, dict]]:
    """Every key and alias, mapped to its canonical key and dataset.

    Raises at import time for a bad catalog, as ``config._load_datasets``
    does, so a broken key never reaches production.
    """
    index: dict[str, tuple[str, dict]] = {}

    def claim(name: str, canonical: str, dataset: dict) -> None:
        if not isinstance(name, str) or not LAYER_KEY_PATTERN.match(name):
            raise ValueError(
                f"layer key {name!r} of dataset {dataset.get('dataset_id')} "
                "must be lowercase letters, digits and single hyphens"
            )
        if name in index or name in VIEW_LAYERS:
            raise ValueError(f"layer key {name!r} is used more than once")
        index[name] = (canonical, dataset)

    for dataset in DATASETS:
        key = dataset.get("layer_key")
        if key is None:
            if _has_map_layer(dataset):
                raise ValueError(
                    f"dataset {dataset['dataset_id']} has a map layer but "
                    "no layer_key"
                )
            continue
        claim(key, key, dataset)
        for alias in dataset.get("layer_key_aliases") or []:
            claim(alias, key, dataset)
    return index


_KEY_INDEX = _build_key_index()
_DATASETS_BY_ID = {d["dataset_id"]: d for d in DATASETS}


def _canopy_values(dataset: dict) -> list[int]:
    for param in dataset.get("parameters") or []:
        if param.get("name") == "canopy_cover":
            return list(param.get("values") or [])
    return []


def _available_end(dataset: dict) -> str:
    # An ongoing dataset (integrated alerts) has no end date: it runs to
    # today, as in revise_date_range.
    return dataset.get("end_date") or str(date.today())


def dataset_controls(dataset: dict) -> list[LayerControl]:
    """The controls of a catalog dataset's layer, in a fixed order."""
    dataset_id = dataset["dataset_id"]
    start = dataset["start_date"]
    end = _available_end(dataset)
    controls: list[LayerControl] = []

    if dataset_id in YEARS_DATASET_IDS:
        controls.append(
            LayerControl(
                name="years",
                type="year_range",
                default=[int(start[:4]), int(end[:4])],
                min=int(start[:4]),
                max=int(end[:4]),
            )
        )
    if dataset_id in YEAR_DATASET_IDS:
        controls.append(
            LayerControl(
                name="year",
                type="year",
                default=int(end[:4]),
                min=int(start[:4]),
                max=int(end[:4]),
            )
        )
    if dataset_id in DATES_DATASET_IDS:
        controls.append(
            LayerControl(
                name="dates",
                type="date_range",
                default=[start, end],
                min=start,
                max=end,
            )
        )
    canopy_values = _canopy_values(dataset)
    if dataset_id in CANOPY_DATASET_IDS and canopy_values:
        within_values = {
            c["value"] for c in dataset.get("context_layers") or []
        }
        controls.append(
            LayerControl(
                name="canopy",
                type="choice",
                default=DEFAULT_CANOPY_COVER,
                values=canopy_values,
                defaults_by_within=(
                    {NATURAL_FOREST: NATURAL_FOREST_DEFAULT_CANOPY_COVER}
                    if NATURAL_FOREST in within_values
                    else None
                ),
            )
        )
    context_layers = dataset.get("context_layers") or []
    if context_layers:
        controls.append(
            LayerControl(
                name="within",
                type="choice",
                default=None,
                values=[c["value"] for c in context_layers],
            )
        )
    sub_layers = catalog_layers(dataset_id)
    if len(sub_layers) > 1:
        controls.append(
            LayerControl(
                name="sub",
                type="choice",
                default=sub_layers[0]["name"],
                values=[layer["name"] for layer in sub_layers],
            )
        )
    return controls


def layer_registry() -> list[LayerRegistryEntry]:
    """Every public layer: catalog datasets first, then view layers."""
    entries = []
    for dataset in DATASETS:
        key = dataset.get("layer_key")
        if key is None:
            continue
        sub_layers = catalog_layers(dataset["dataset_id"])
        entries.append(
            LayerRegistryEntry(
                key=key,
                aliases=list(dataset.get("layer_key_aliases") or []),
                kind="dataset",
                name=dataset["dataset_name"],
                dataset_id=dataset["dataset_id"],
                controls=dataset_controls(dataset),
                sub_layers=(
                    [
                        SubLayer(
                            name=layer["name"],
                            title=layer.get("title"),
                            description=layer.get("description"),
                        )
                        for layer in sub_layers
                    ]
                    if len(sub_layers) > 1
                    else []
                ),
            )
        )
    for key, (name, _, _) in VIEW_LAYERS.items():
        entries.append(LayerRegistryEntry(key=key, kind="view", name=name))
    return entries


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_iso_date(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise _InvalidParams(f"{name} must hold ISO dates")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise _InvalidParams(f"{name} must hold ISO dates") from exc


def _requested_range(control: LayerControl, value: Any) -> tuple[str, str]:
    """The date range that a years, year or dates value asks for."""
    if control.type == "year_range":
        if (
            not isinstance(value, list)
            or len(value) != 2
            or not all(_is_int(v) for v in value)
        ):
            raise _InvalidParams("years must be two years, [start, end]")
        first, last = value
        if first > last:
            raise _InvalidParams("years must start before they end")
        return f"{first:04d}-01-01", f"{last:04d}-12-31"
    if control.type == "year":
        if not _is_int(value):
            raise _InvalidParams("year must be a year")
        return f"{value:04d}-01-01", f"{value:04d}-12-31"
    if not isinstance(value, list) or len(value) != 2:
        raise _InvalidParams("dates must be two ISO dates, [start, end]")
    first = _parse_iso_date(value[0], "dates")
    last = _parse_iso_date(value[1], "dates")
    if first > last:
        raise _InvalidParams("dates must start before they end")
    return first, last


def _effective_range_value(control: LayerControl, start: str, end: str) -> Any:
    if control.type == "year_range":
        return [int(start[:4]), int(end[:4])]
    if control.type == "year":
        return int(end[:4])
    return [start, end]


def _absolute(tile_url: Optional[str]) -> Optional[str]:
    if tile_url and not tile_url.startswith("http"):
        return SharedSettings.eoapi_base_url + tile_url
    return tile_url


def _resolve_view_layer(
    ref: LayerRef,
) -> Union[ResolvedLayer, UnresolvedLayer]:
    name, dataset_id, context_value = VIEW_LAYERS[ref.key]
    if ref.params:
        return UnresolvedLayer(
            key=ref.key,
            reason="invalid_params",
            detail=f"{ref.key} takes no parameters",
        )
    context = next(
        c
        for c in _DATASETS_BY_ID[dataset_id]["context_layers"]
        if c["value"] == context_value
    )
    return ResolvedLayer(
        key=ref.key,
        name=name,
        params={},
        defaults={},
        layers=[
            TileLayer(
                name=ref.key,
                tile_url=_absolute(context["tile_url"]),
                title=name,
            )
        ],
    )


def _without_none(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None}


async def resolve_layer_ref(
    ref: LayerRef,
) -> Union[ResolvedLayer, UnresolvedLayer]:
    """The tiles for one layer reference, or the reason it does not resolve.

    A range outside the data is clamped, as the agent clamps it, and the
    clamped value is in ``params``. A range with no data left after the clamp,
    an unknown parameter or a value that is not allowed does not resolve.
    """
    if ref.key in VIEW_LAYERS:
        return _resolve_view_layer(ref)
    found = _KEY_INDEX.get(ref.key)
    if found is None:
        return UnresolvedLayer(
            key=ref.key,
            reason="unknown_key",
            detail=f"no layer has the key {ref.key!r}",
        )
    key, dataset = found
    try:
        return await _resolve_dataset_layer(key, dataset, ref.params)
    except _InvalidParams as exc:
        return UnresolvedLayer(
            key=key, reason="invalid_params", detail=str(exc)
        )


async def _resolve_dataset_layer(
    key: str, dataset: dict, params: dict[str, Any]
) -> ResolvedLayer:
    controls = {c.name: c for c in dataset_controls(dataset)}
    unknown = sorted(set(params) - set(controls))
    if unknown:
        raise _InvalidParams(
            f"{key} has no parameter {', '.join(unknown)}"
            + (f"; it takes {', '.join(controls)}" if controls else "")
        )

    def choice(name: str) -> Any:
        control = controls.get(name)
        if control is None:
            return None
        value = params.get(name, control.default)
        if value is not None and value not in (control.values or []):
            allowed = ", ".join(str(v) for v in control.values or [])
            raise _InvalidParams(f"{name} must be one of {allowed}")
        return value

    within = choice("within")
    sub = choice("sub")
    canopy_control = controls.get("canopy")
    canopy_default = None
    if canopy_control is not None:
        canopy_default = (canopy_control.defaults_by_within or {}).get(
            within, canopy_control.default
        )
        canopy = params.get("canopy", canopy_default)
        if canopy not in (canopy_control.values or []):
            allowed = ", ".join(str(v) for v in canopy_control.values or [])
            raise _InvalidParams(f"canopy must be one of {allowed}")
    else:
        canopy = None

    range_control = next(
        (
            c
            for c in controls.values()
            if c.type in ("year_range", "year", "date_range")
        ),
        None,
    )
    requested_start = requested_end = None
    if range_control is not None and range_control.name in params:
        requested_start, requested_end = _requested_range(
            range_control, params[range_control.name]
        )
    start, end, _ = await revise_date_range(
        requested_start, requested_end, dataset["dataset_id"], within
    )
    # Only a range the reference controls can run out of data. A dataset
    # with fixed dates (tree cover within primary forest) can come back with
    # a crossed range, and its tiles do not use the dates.
    if start > end:
        if range_control is not None:
            raise _InvalidParams(
                f"{key} has no data in the requested range"
                + (f" within {within}" if within else "")
            )
        start, end = dataset["start_date"], _available_end(dataset)

    selection = SimpleNamespace(
        dataset_id=dataset["dataset_id"],
        context_layer=within,
        parameters=(
            [SimpleNamespace(name="canopy_cover", values=[canopy])]
            if canopy is not None
            else None
        ),
    )
    _, context_layers, layers = get_tile_services_for_dataset(
        selection, pd.Series(dataset), start, end
    )
    if sub is not None:
        layers = [layer for layer in layers if layer.name == sub]

    canopy_overlay = next(
        (c for c in context_layers if c.name == "canopy_cover"), None
    )
    context_layer = next(
        (c for c in context_layers if c.name != "canopy_cover"), None
    )

    defaults = {
        name: (canopy_default if name == "canopy" else control.default)
        for name, control in controls.items()
    }
    effective = {
        "within": within,
        "sub": sub,
        "canopy": canopy,
    }
    if range_control is not None:
        effective[range_control.name] = _effective_range_value(
            range_control, start, end
        )

    return ResolvedLayer(
        key=key,
        name=dataset["dataset_name"],
        dataset_id=dataset["dataset_id"],
        params=_without_none({name: effective.get(name) for name in controls}),
        defaults=_without_none(defaults),
        start_date=start,
        end_date=end,
        layers=[
            TileLayer(
                name=layer.name,
                tile_url=layer.tile_url,
                title=layer.title,
                description=layer.description,
            )
            for layer in layers
        ],
        context_layer=(
            TileLayer(name=context_layer.name, tile_url=context_layer.tile_url)
            if context_layer and context_layer.tile_url
            else None
        ),
        canopy_overlay=(
            TileLayer(
                name=canopy_overlay.name, tile_url=canopy_overlay.tile_url
            )
            if canopy_overlay and canopy_overlay.tile_url
            else None
        ),
    )


def layer_ref_for_dataset(dataset: dict) -> Optional[dict[str, Any]]:
    """The layer reference for a dataset as the agent selected it.

    ``pick_dataset`` and ``pull_data`` put it on the stream at
    ``dataset.layer_ref``, so the frontend can store the same reference that
    the legend writes. None for a dataset with no map layer.
    """
    source = _DATASETS_BY_ID.get(dataset.get("dataset_id"))
    if source is None or source.get("layer_key") is None:
        return None
    params: dict[str, Any] = {}
    start, end = dataset.get("start_date"), dataset.get("end_date")
    for control in dataset_controls(source):
        if control.name == "within":
            value = dataset.get("context_layer")
            if value in (control.values or []):
                params["within"] = value
        elif control.name == "canopy":
            requested = [
                v
                for p in dataset.get("parameters") or []
                if _param_name(p) == "canopy_cover"
                for v in _param_values(p)
            ]
            by_within: dict[str, Any] = dict(control.defaults_by_within or {})
            within_value = dataset.get("context_layer")
            if requested:
                params["canopy"] = max(requested)
            elif within_value in by_within:
                params["canopy"] = by_within[within_value]
            else:
                params["canopy"] = control.default
        elif control.name == "sub":
            selected = dataset.get("selected_layer")
            params["sub"] = (
                selected
                if selected in (control.values or [])
                else control.default
            )
        elif start and end:
            params[control.name] = _effective_range_value(
                control, str(start), str(end)
            )
    return {"key": source["layer_key"], "params": params}


def _param_name(param: Any) -> Optional[str]:
    return (
        param.get("name")
        if isinstance(param, dict)
        else getattr(param, "name", None)
    )


def _param_values(param: Any) -> list:
    values = (
        param.get("values")
        if isinstance(param, dict)
        else getattr(param, "values", None)
    )
    return list(values or [])


def with_layer_ref(dataset: dict) -> dict:
    """The dataset with its ``layer_ref``, for the stream. Additive: a
    failure to build the reference leaves the dataset as it was."""
    try:
        ref = layer_ref_for_dataset(dataset)
    except Exception:
        logger.exception("Could not build the layer reference")
        ref = None
    return {**dataset, "layer_ref": ref}
