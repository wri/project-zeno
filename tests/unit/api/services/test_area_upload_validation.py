"""Unit tests for ``validate_features``, the rule step every upload shares.

These feed it hand-built ``RawFeature``s, with no file and no format, to show
the rules belong to the shared step and not to any one reader.
"""

import json

import pytest
from shapely.geometry import Point, box

from src.api.services.area_upload import (
    MAX_FEATURES,
    RawFeature,
    UploadValidationError,
    read_csv,
    read_geojson,
    validate_features,
)


def _errors(features, **kwargs):
    with pytest.raises(UploadValidationError) as excinfo:
        validate_features(features, label="feature", **kwargs)
    return excinfo.value.errors


def test_valid_feature_becomes_a_parsed_feature():
    [parsed] = validate_features(
        [
            RawFeature(
                1, {"Name": " North ", "region": "Kivu"}, box(0, 0, 1, 1)
            )
        ],
        label="feature",
    )
    assert parsed.name == "North"
    # The name attribute is not repeated in the properties.
    assert parsed.properties == {"region": "Kivu"}
    assert json.loads(parsed.geometry)["type"] == "Polygon"


def test_feature_with_only_a_name_has_no_properties():
    [parsed] = validate_features(
        [RawFeature(1, {"name": "A"}, box(0, 0, 1, 1))], label="feature"
    )
    assert parsed.properties is None


def test_every_problem_is_reported_with_the_label_and_position():
    errors = _errors(
        [
            RawFeature(1, {"name": "Ok"}, box(0, 0, 1, 1)),
            RawFeature(2, {}, box(0, 0, 1, 1)),
            RawFeature(3, {"name": "Dot"}, Point(1, 2)),
            RawFeature(4, {"name": "None"}, None),
            RawFeature(5, {"name": "Far"}, box(500000, 0, 500001, 1)),
            RawFeature(6, {"name": "Bad"}, geometry_error="invalid WKT (x)"),
            RawFeature(7, {"name": "A", "NAME": "B"}, box(0, 0, 1, 1)),
            RawFeature(8, {}, read_error="not a GeoJSON Feature"),
        ]
    )
    assert errors == [
        "feature 2: name is empty",
        "feature 3: geometry must be a Polygon or MultiPolygon, got Point",
        "feature 4: geometry is missing",
        "feature 5: coordinates out of range; geom must be WGS84 lon/lat "
        "degrees",
        "feature 6: invalid WKT (x)",
        "feature 7: duplicate property: name",
        "feature 8: not a GeoJSON Feature",
    ]


def test_name_and_geometry_errors_on_one_feature_are_both_reported():
    errors = _errors([RawFeature(1, {}, geometry_error="geom is empty")])
    assert errors == ["feature 1: name is empty", "feature 1: geom is empty"]


def test_a_read_error_skips_the_other_checks():
    """A feature the reader could not read has no name to check."""
    errors = _errors(
        [RawFeature(1, {}, read_error="could not read the row (x)")]
    )
    assert errors == ["feature 1: could not read the row (x)"]


def test_the_label_names_the_feature():
    with pytest.raises(UploadValidationError) as excinfo:
        validate_features([RawFeature(3, {}, box(0, 0, 1, 1))], label="row")
    assert excinfo.value.errors == ["row 3: name is empty"]


def test_tolerance_admits_reprojection_drift_only_when_asked():
    nudged = box(179.9, 10, 180 + 5e-7, 11)
    feature = RawFeature(1, {"name": "Edge"}, nudged)
    assert validate_features([feature], label="feature", tolerance=1e-6)
    assert "coordinates out of range" in _errors([feature])[0]


def test_the_cap_keeps_the_errors_already_found():
    features = [RawFeature(1, {"name": "Bad"}, Point(0, 0))] + [
        RawFeature(i, {"name": f"Area {i}"}, box(0, 0, 1, 1))
        for i in range(2, MAX_FEATURES + 2)
    ]
    errors = _errors(features)
    assert errors[0].startswith("feature 1: geometry must be")
    assert errors[-1] == f"too many features; the limit is {MAX_FEATURES}"


def test_exactly_the_cap_is_accepted():
    features = [
        RawFeature(i, {"name": f"Area {i}"}, box(0, 0, 1, 1))
        for i in range(1, MAX_FEATURES + 1)
    ]
    assert len(validate_features(features, label="feature")) == MAX_FEATURES


def test_readers_stop_one_feature_past_the_cap():
    """The rest of an oversized file is never parsed, only refused."""
    square = box(0, 0, 1, 1)
    count = MAX_FEATURES + 100
    rows = "".join(f'Area {i},"{square.wkt}"\n' for i in range(count))
    collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": f"Area {i}"},
                "geometry": square.__geo_interface__,
            }
            for i in range(count)
        ],
    }

    assert len(read_csv(f"name,geom\n{rows}".encode())) == MAX_FEATURES + 1
    assert (
        len(read_geojson(json.dumps(collection).encode())) == MAX_FEATURES + 1
    )
