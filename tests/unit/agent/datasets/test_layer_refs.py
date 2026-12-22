"""Public layer keys, their controls, and the layer reference resolver."""

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from src.agent.datasets import layer_refs
from src.agent.datasets.config import DATASETS
from src.agent.datasets.layer_refs import (
    LayerRef,
    ResolvedLayer,
    UnresolvedLayer,
    layer_ref_for_dataset,
    layer_registry,
    resolve_layer_ref,
    with_layer_ref,
)
from src.agent.datasets.tiles import (
    get_tile_services_for_dataset,
    with_date_range,
)

# The keys and controls agreed in "Proposal: Map workspace state in the URL".
# A key is permanent: change this table only to add a layer.
EXPECTED_KEYS = {
    "land-cover": (1, ["year"]),
    "grasslands": (2, ["year"]),
    "natural-lands": (3, []),
    "tcl": (4, ["years", "canopy", "within"]),
    "tree-cover-gain": (5, []),
    "forest-net-flux": (6, ["canopy"]),
    "tree-cover": (7, ["canopy", "within"]),
    "tcl-drivers": (8, ["canopy"]),
    "tcl-fires": (10, ["years", "canopy", "within"]),
    "integrated-alerts": (11, ["dates", "within"]),
    "lgms": (12, ["sub"]),
    "viirs-alerts": (13, []),
    "primary-forest": (None, []),
    "intact-forest": (None, []),
}


def _dataset(dataset_id: int) -> dict:
    return next(d for d in DATASETS if d["dataset_id"] == dataset_id)


async def _resolve(key: str, **params) -> ResolvedLayer:
    result = await resolve_layer_ref(LayerRef(key=key, params=params))
    assert isinstance(result, ResolvedLayer), result
    return result


async def _unresolved(key: str, **params) -> UnresolvedLayer:
    result = await resolve_layer_ref(LayerRef(key=key, params=params))
    assert isinstance(result, UnresolvedLayer), result
    return result


def test_registry_has_the_agreed_keys_and_controls():
    registry = {
        entry.key: (entry.dataset_id, [c.name for c in entry.controls])
        for entry in layer_registry()
    }

    assert registry == EXPECTED_KEYS


def test_every_dataset_with_a_map_layer_has_a_key():
    for dataset in DATASETS:
        has_layer = bool(dataset.get("tile_url") or dataset.get("layers"))
        assert has_layer == ("layer_key" in dataset), dataset["dataset_id"]


def test_registry_lists_lgms_sub_layers():
    lgms = next(e for e in layer_registry() if e.key == "lgms")

    assert [s.name for s in lgms.sub_layers] == [
        layer["name"] for layer in _dataset(12)["layers"]
    ]


def test_canopy_default_depends_on_natural_forest():
    tcl = next(e for e in layer_registry() if e.key == "tcl")
    canopy = next(c for c in tcl.controls if c.name == "canopy")

    assert canopy.default == 30
    assert canopy.defaults_by_within == {"natural_forest": 10}


@pytest.mark.parametrize(
    "datasets, message",
    [
        (
            [{"dataset_id": 1, "layer_key": "tcl", "tile_url": "x"}]
            + [{"dataset_id": 2, "layer_key": "tcl", "tile_url": "x"}],
            "more than once",
        ),
        (
            [{"dataset_id": 1, "layer_key": "Tree_Cover", "tile_url": "x"}],
            "lowercase",
        ),
        ([{"dataset_id": 1, "tile_url": "x"}], "no layer_key"),
        (
            [
                {
                    "dataset_id": 1,
                    "layer_key": "a",
                    "layer_key_aliases": ["primary-forest"],
                    "tile_url": "x",
                }
            ],
            "more than once",
        ),
    ],
)
def test_bad_catalog_keys_are_refused(monkeypatch, datasets, message):
    monkeypatch.setattr(layer_refs, "DATASETS", datasets)

    with pytest.raises(ValueError, match=message):
        layer_refs._build_key_index()


@pytest.mark.asyncio
async def test_a_rolling_dataset_resolves_without_a_start_date():
    result = await _resolve("viirs-alerts")

    assert result.dataset_id == 13
    assert result.params == {}
    assert [layer.tile_url for layer in result.layers] == [
        _dataset(13)["tile_url"]
    ]
    start = date.fromisoformat(result.start_date)
    end = date.fromisoformat(result.end_date)
    assert (end - start).days == _dataset(13)["rolling_days"] - 1


@pytest.mark.asyncio
async def test_an_alias_resolves_to_its_canonical_key(monkeypatch):
    dataset = {**_dataset(4), "layer_key_aliases": ["tree-cover-loss"]}
    monkeypatch.setattr(
        layer_refs,
        "_KEY_INDEX",
        {**layer_refs._KEY_INDEX, "tree-cover-loss": ("tcl", dataset)},
    )

    result = await _resolve("tree-cover-loss")

    assert result.key == "tcl"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "dataset_id, context_layer, canopy, start, end",
    [
        (4, "primary_forest", 30, "2018-01-01", "2022-12-31"),
        (4, "natural_forest", 10, "2021-01-01", "2025-12-31"),
        (4, None, 50, "2001-01-01", "2025-12-31"),
        (10, "intact_forest", 75, "2010-01-01", "2012-12-31"),
        (11, None, None, "2025-01-01", "2025-06-30"),
        (1, None, None, "2020-01-01", "2020-12-31"),
        (6, None, 50, "2001-01-01", "2025-12-31"),
        (8, None, 20, "2001-01-01", "2025-12-31"),
    ],
)
async def test_a_reference_gets_the_tiles_the_agent_gets(
    dataset_id, context_layer, canopy, start, end
):
    """The resolver and pick_dataset share one tile function, so the same
    choice gives the same tiles."""
    selection = SimpleNamespace(
        dataset_id=dataset_id,
        context_layer=context_layer,
        parameters=(
            [SimpleNamespace(name="canopy_cover", values=[canopy])]
            if canopy is not None
            else None
        ),
    )
    _, context_layers, layers = get_tile_services_for_dataset(
        selection, pd.Series(_dataset(dataset_id)), start, end
    )
    picked = {
        "dataset_id": dataset_id,
        "context_layer": context_layer,
        "parameters": (
            [{"name": "canopy_cover", "values": [canopy]}]
            if canopy is not None
            else None
        ),
        "start_date": start,
        "end_date": end,
    }
    ref = layer_ref_for_dataset(picked)

    result = await _resolve(ref["key"], **ref["params"])

    assert [layer.tile_url for layer in result.layers] == [
        layer.tile_url for layer in layers
    ]
    resolved_context = [
        layer.tile_url
        for layer in (result.context_layer, result.canopy_overlay)
        if layer is not None
    ]
    assert resolved_context == [layer.tile_url for layer in context_layers]
    assert (result.start_date, result.end_date) == (start, end)


@pytest.mark.asyncio
async def test_omitted_parameters_take_their_defaults():
    result = await _resolve("tcl")

    assert result.params == {"years": [2001, 2025], "canopy": 30}
    assert result.defaults == result.params
    assert result.context_layer is None
    assert result.canopy_overlay is not None
    assert "start_year=2001&end_year=2025" in result.layers[0].tile_url


@pytest.mark.asyncio
async def test_natural_forest_clamps_years_and_lowers_the_canopy():
    result = await _resolve("tcl", within="natural_forest", years=[2015, 2023])

    assert result.params == {
        "years": [2021, 2023],
        "canopy": 10,
        "within": "natural_forest",
    }
    assert result.canopy_overlay is None
    assert "tree_cover_density_threshold=10" in result.layers[0].tile_url


@pytest.mark.asyncio
async def test_fixed_dates_with_a_later_context_layer_still_resolve():
    result = await _resolve("tree-cover", within="primary_forest")

    assert (result.start_date, result.end_date) == ("2000-01-01", "2000-12-31")
    assert result.context_layer.name == "primary_forest"


@pytest.mark.asyncio
async def test_lgms_draws_the_chosen_sub_layer_only():
    result = await _resolve("lgms", sub="lulucf")

    assert [layer.name for layer in result.layers] == ["lulucf"]
    assert result.defaults == {"sub": "lgms"}


@pytest.mark.asyncio
async def test_land_cover_takes_its_year():
    result = await _resolve("land-cover", year=2018)

    assert result.params == {"year": 2018}
    assert "global_land_cover_2018.tif" in result.layers[0].tile_url


@pytest.mark.asyncio
async def test_view_layer_resolves_to_the_tcl_context_tiles():
    result = await _resolve("primary-forest")
    tcl_primary = next(
        c
        for c in _dataset(4)["context_layers"]
        if c["value"] == "primary_forest"
    )

    assert [layer.tile_url for layer in result.layers] == [
        tcl_primary["tile_url"]
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key, params, reason, detail",
    [
        ("nope", {}, "unknown_key", "no layer has the key"),
        ("tcl", {"canopy": 33}, "invalid_params", "canopy must be one of"),
        ("tcl", {"canopy": True}, "invalid_params", "canopy must be one of"),
        ("tcl", {"within": "moon"}, "invalid_params", "within must be one of"),
        ("tcl", {"year": 2020}, "invalid_params", "has no parameter year"),
        ("tcl", {"years": [2022, 2018]}, "invalid_params", "start before"),
        ("tcl", {"years": "2018-2022"}, "invalid_params", "two years"),
        (
            "tcl",
            {"years": [2001, 2003], "within": "natural_forest"},
            "invalid_params",
            "no data in the requested range within natural_forest",
        ),
        ("land-cover", {"year": 2030}, "invalid_params", "no data"),
        (
            "integrated-alerts",
            {"dates": ["2025-01-01", "June"]},
            "invalid_params",
            "ISO dates",
        ),
        ("lgms", {"sub": "all"}, "invalid_params", "sub must be one of"),
        ("primary-forest", {"canopy": 30}, "invalid_params", "no parameters"),
    ],
)
async def test_a_bad_reference_carries_a_reason(key, params, reason, detail):
    result = await _unresolved(key, **params)

    assert result.reason == reason
    assert detail in result.detail


def test_no_layer_ref_for_a_dataset_without_a_map_layer():
    assert layer_ref_for_dataset({"dataset_id": 9}) is None
    assert layer_ref_for_dataset({"dataset_id": 999}) is None


def test_layer_ref_uses_the_selected_lgms_layer():
    ref = layer_ref_for_dataset(
        {"dataset_id": 12, "selected_layer": "cropland"}
    )

    assert ref == {"key": "lgms", "params": {"sub": "cropland"}}


def test_layer_ref_takes_the_largest_requested_canopy():
    """get_tile_services_for_dataset draws max(values); the reference must
    name the same threshold."""
    ref = layer_ref_for_dataset(
        {
            "dataset_id": 4,
            "parameters": [{"name": "canopy_cover", "values": [15, 30]}],
            "start_date": "2018-01-01",
            "end_date": "2022-12-31",
        }
    )

    assert ref == {
        "key": "tcl",
        "params": {"years": [2018, 2022], "canopy": 30},
    }


def test_a_broken_reference_leaves_the_dataset_as_it_was(monkeypatch):
    def broken(_dataset):
        raise RuntimeError("boom")

    monkeypatch.setattr(layer_refs, "layer_ref_for_dataset", broken)

    assert with_layer_ref({"dataset_id": 4}) == {
        "dataset_id": 4,
        "layer_ref": None,
    }


def test_a_moved_dataset_carries_the_moved_reference():
    moved = with_date_range(
        {"dataset_id": 4, "context_layer": None}, "2019-01-01", "2020-12-31"
    )

    assert moved["layer_ref"] == {
        "key": "tcl",
        "params": {"years": [2019, 2020], "canopy": 30},
    }
