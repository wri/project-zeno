"""Text references to an AOI and to a dataset selection."""

import pytest

from src.agent.datasets.config import DATASETS
from src.agent.selection_refs import (
    SelectionRefError,
    dataset_ref_or_none,
    format_aoi_ref,
    format_dataset_ref,
    parse_aoi_ref,
    parse_dataset_ref,
)

TREE_COVER_LOSS = 4


def test_aoi_ref_round_trip():
    aoi = {"source": "gadm", "src_id": "BRA.14_1", "name": "Pará"}
    assert parse_aoi_ref(format_aoi_ref(aoi)) == ("gadm", "BRA.14_1")


def test_aoi_ref_splits_on_the_first_colon_only():
    assert parse_aoi_ref("custom:a:b") == ("custom", "a:b")


@pytest.mark.parametrize("ref", ["BRA", "gadm:", ":BRA", ""])
def test_a_malformed_aoi_ref_is_refused(ref):
    with pytest.raises(SelectionRefError, match="<source>:<src_id>"):
        parse_aoi_ref(ref)


def test_an_unknown_aoi_source_is_refused():
    with pytest.raises(SelectionRefError, match="unknown source 'osm'"):
        parse_aoi_ref("osm:123")


def test_dataset_ref_round_trip():
    selection = {
        "dataset_id": TREE_COVER_LOSS,
        "context_layer": "primary_forest",
        "selected_layer": None,
        "parameters": [{"name": "canopy_cover", "values": [30]}],
    }
    ref = format_dataset_ref(selection)
    assert ref == "4;context_layer=primary_forest;canopy_cover=30"

    parsed = parse_dataset_ref(ref)
    assert parsed["dataset_id"] == TREE_COVER_LOSS
    assert parsed["context_layer"] == "primary_forest"
    assert parsed["parameters"][0]["name"] == "canopy_cover"
    # The catalog types the values, so 30 comes back as an int.
    assert parsed["parameters"][0]["values"] == [30]


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda d: d["dataset_name"])
def test_every_catalog_dataset_and_context_layer_parses(dataset):
    for layer in [None] + [
        c["value"] for c in dataset.get("context_layers") or []
    ]:
        selection = {
            "dataset_id": dataset["dataset_id"],
            "context_layer": layer,
        }
        parsed = parse_dataset_ref(format_dataset_ref(selection))
        assert parsed["dataset_id"] == dataset["dataset_id"]
        assert parsed["context_layer"] == layer


def test_a_dataset_ref_without_an_id_is_refused():
    with pytest.raises(SelectionRefError, match="does not start"):
        parse_dataset_ref("tree cover loss")


def test_an_unknown_dataset_id_is_refused():
    with pytest.raises(SelectionRefError, match="Unknown dataset id 999"):
        parse_dataset_ref("999")


def test_a_context_layer_of_another_dataset_is_refused():
    with pytest.raises(SelectionRefError, match="not a context layer"):
        parse_dataset_ref("5;context_layer=primary_forest")


def test_a_parameter_value_outside_the_catalog_is_refused():
    with pytest.raises(SelectionRefError, match="not a valid value"):
        parse_dataset_ref("4;canopy_cover=42")


def test_an_unknown_key_is_refused():
    with pytest.raises(SelectionRefError, match="unknown key 'color'"):
        parse_dataset_ref("4;color=red")


def test_no_dataset_has_no_ref():
    assert dataset_ref_or_none(None) is None
    assert dataset_ref_or_none({"dataset_id": None}) is None
