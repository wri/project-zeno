"""Unit tests for ``validate_features``, the rule step every upload shares.

These feed it hand-built ``RawFeature``s, with no file and no format, to show
the rules belong to the shared step and not to any one reader.
"""

import json

import pytest
from shapely.geometry import Point, Polygon, box, shape

from src.api.services.area_upload import (
    MAX_FEATURES,
    MAX_NAME_LENGTH,
    RawFeature,
    UploadValidationError,
    read_csv,
    read_geojson,
    validate_features,
)

SQUARE = box(0, 0, 1, 1)


def _validate(features, label="feature", filename="plots.csv", **kwargs):
    return validate_features(
        features, label=label, filename=filename, **kwargs
    )


def _errors(features, **kwargs):
    with pytest.raises(UploadValidationError) as excinfo:
        _validate(features, **kwargs)
    return excinfo.value.errors


def _user_properties(parsed):
    return {k: v for k, v in parsed.properties.items() if k != "_gnw"}


# --- Names (PZB-1617) ------------------------------------------------------


@pytest.mark.parametrize("properties", [{}, {"name": ""}, {"NAME": "   "}])
def test_missing_or_blank_name_falls_back_to_file_and_position(properties):
    [parsed] = _validate([RawFeature(3, properties, SQUARE)])
    assert parsed.name == "plots 3"


def test_fallback_uses_the_feature_position_not_the_list_position():
    """Position in the file, so the name matches the row the user sees."""
    parsed = _validate(
        [RawFeature(7, {}, SQUARE), RawFeature(12, {}, SQUARE)],
        filename="Field Survey.geojson",
    )
    assert [p.name for p in parsed] == ["Field Survey 7", "Field Survey 12"]


def test_long_name_is_trimmed_and_cut_to_the_limit():
    long_name = "  " + "x" * (MAX_NAME_LENGTH + 50) + "  "
    [parsed] = _validate([RawFeature(1, {"name": long_name}, SQUARE)])
    assert parsed.name == "x" * MAX_NAME_LENGTH


def test_long_file_name_is_cut_before_the_position():
    """The position survives the cut, so fallback names stay distinct."""
    filename = "f" * (MAX_NAME_LENGTH + 20) + ".csv"
    [parsed] = _validate([RawFeature(321, {}, SQUARE)], filename=filename)
    assert len(parsed.name) == MAX_NAME_LENGTH
    assert parsed.name.endswith(" 321")


@pytest.mark.parametrize("filename", [" .csv", ""])
def test_a_blank_file_name_falls_back_to_area(filename):
    [parsed] = _validate([RawFeature(2, {}, SQUARE)], filename=filename)
    assert parsed.name == "area 2"


def test_non_string_name_is_kept_as_text():
    [parsed] = _validate([RawFeature(1, {"name": 42}, SQUARE)])
    assert parsed.name == "42"


def test_name_and_NAME_together_are_an_error_for_that_feature():
    errors = _errors(
        [
            RawFeature(1, {"name": "A"}, SQUARE),
            RawFeature(2, {"name": "A", "NAME": "B"}, SQUARE),
        ]
    )
    assert errors == ["feature 2: duplicate property: name"]


# --- Attributes and _gnw (PZB-1617) ----------------------------------------


def test_every_attribute_is_kept_with_its_type():
    attributes = {"code": 7, "tags": ["a"], "meta": {"k": None}, "ok": True}
    [parsed] = _validate([RawFeature(1, {"name": "A", **attributes}, SQUARE)])
    assert _user_properties(parsed) == attributes


def test_gnw_records_the_file_position_and_geometry_type():
    multi = SQUARE.union(box(2, 0, 3, 1))
    [parsed] = _validate([RawFeature(4, {}, multi)], filename="plots.csv")
    assert parsed.properties["_gnw"] == {
        "filename": "plots.csv",
        "feature_index": 4,
        "source_geometry_type": "MultiPolygon",
        "repaired": False,
    }


def test_a_user_gnw_attribute_is_kept_as_gnw_user():
    user_value = {"mine": True}
    [parsed] = _validate([RawFeature(1, {"_gnw": user_value}, SQUARE)])
    assert parsed.properties["_gnw_user"] == user_value
    assert parsed.properties["_gnw"]["feature_index"] == 1


def test_gnw_user_is_never_overwritten():
    """An existing _gnw_user keeps its value; the moved _gnw takes the next."""
    [parsed] = _validate(
        [RawFeature(1, {"_gnw": "theirs", "_gnw_user": "also"}, SQUARE)]
    )
    assert parsed.properties["_gnw_user"] == "also"
    assert parsed.properties["_gnw_user_2"] == "theirs"


# --- Repair (PZB-1619) ----------------------------------------------------


def test_a_bow_tie_is_repaired_into_its_two_triangles():
    bow_tie = Polygon([(0, 0), (1, 1), (1, 0), (0, 1), (0, 0)])
    [parsed] = _validate([RawFeature(1, {}, bow_tie)])
    stored = shape(json.loads(parsed.geometry))
    assert stored.is_valid
    assert stored.geom_type == "MultiPolygon"
    assert stored.area == pytest.approx(0.5)
    assert parsed.repaired is True
    assert parsed.properties["_gnw"]["repaired"] is True
    # The type the file held, not the repaired one.
    assert parsed.properties["_gnw"]["source_geometry_type"] == "Polygon"


@pytest.mark.parametrize(
    "points",
    [
        [(0, 0), (1, 1), (2, 2), (0, 0)],  # All on one line.
        # Python's JSON reader accepts NaN, which must never be stored.
        [(0, 0), (float("nan"), 0), (1, 1), (0, 0)],
    ],
)
def test_a_shape_with_no_area_left_after_repair_is_an_error(points):
    assert _errors([RawFeature(2, {}, Polygon(points))]) == [
        "feature 2: geometry is invalid and could not be repaired"
    ]


def test_a_3d_shape_is_stored_in_2d_and_not_marked_repaired():
    cube_face = Polygon([(0, 0, 5), (1, 0, 5), (1, 1, 5), (0, 0, 5)])
    [parsed] = _validate([RawFeature(1, {}, cube_face)])
    assert not shape(json.loads(parsed.geometry)).has_z
    assert parsed.repaired is False


_CLOSED = [[0, 0], [4, 0], [4, 4], [0, 0]]
_OPEN = [[1, 1], [2, 1], [2, 2]]


@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "Polygon", "coordinates": [_OPEN]},
        # An open hole, behind a closed outer ring.
        {"type": "Polygon", "coordinates": [_CLOSED, _OPEN]},
        # An open ring in the second part of a MultiPolygon.
        {"type": "MultiPolygon", "coordinates": [[_CLOSED], [_OPEN]]},
    ],
)
def test_an_unclosed_geojson_ring_names_the_problem(geometry):
    """shape() would close these silently, so the file's coordinates count."""
    feature = {"type": "Feature", "properties": {}, "geometry": geometry}
    [raw] = read_geojson(json.dumps(feature).encode())
    assert raw.geometry is None
    assert raw.geometry_error == "boundary is not closed"


def test_an_unclosed_wkt_ring_names_the_problem():
    [feature] = read_csv(b'geom\n"POLYGON ((0 0, 1 0, 1 1, 0 1))"\n')
    assert feature.geometry_error == "boundary is not closed"


# --- Errors, labels and the cap (PZB-1615) ---------------------------------


def test_every_problem_is_reported_with_the_label_and_position():
    errors = _errors(
        [
            RawFeature(1, {"name": "Ok"}, SQUARE),
            RawFeature(2, {"name": "Dot"}, Point(1, 2)),
            RawFeature(3, {"name": "None"}, None),
            RawFeature(4, {"name": "Far"}, box(500000, 0, 500001, 1)),
            RawFeature(5, {"name": "Bad"}, geometry_error="invalid WKT (x)"),
            RawFeature(6, {}, read_error="not a GeoJSON Feature"),
        ]
    )
    assert errors == [
        "feature 2: geometry must be a Polygon or MultiPolygon, got Point",
        "feature 3: geometry is missing",
        "feature 4: coordinates out of range; geom must be WGS84 lon/lat "
        "degrees",
        "feature 5: invalid WKT (x)",
        "feature 6: not a GeoJSON Feature",
    ]


def test_a_read_error_skips_the_other_checks():
    """A feature the reader could not read has nothing else to check."""
    errors = _errors(
        [RawFeature(1, {}, read_error="could not read the row (x)")]
    )
    assert errors == ["feature 1: could not read the row (x)"]


def test_tolerance_admits_reprojection_drift_only_when_asked():
    nudged = box(179.9, 10, 180 + 5e-7, 11)
    feature = RawFeature(1, {"name": "Edge"}, nudged)
    assert _validate([feature], tolerance=1e-6)
    assert "coordinates out of range" in _errors([feature])[0]


def test_the_cap_keeps_the_errors_already_found():
    features = [RawFeature(1, {"name": "Bad"}, Point(0, 0))] + [
        RawFeature(i, {"name": f"Area {i}"}, SQUARE)
        for i in range(2, MAX_FEATURES + 2)
    ]
    errors = _errors(features)
    assert errors[0].startswith("feature 1: geometry must be")
    assert errors[-1] == f"too many features; the limit is {MAX_FEATURES}"


def test_exactly_the_cap_is_accepted():
    features = [
        RawFeature(i, {"name": f"Area {i}"}, SQUARE)
        for i in range(1, MAX_FEATURES + 1)
    ]
    assert len(_validate(features)) == MAX_FEATURES


def test_readers_stop_one_feature_past_the_cap():
    """The rest of an oversized file is never parsed, only refused."""
    count = MAX_FEATURES + 100
    rows = "".join(f'Area {i},"{SQUARE.wkt}"\n' for i in range(count))
    collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": f"Area {i}"},
                "geometry": SQUARE.__geo_interface__,
            }
            for i in range(count)
        ],
    }

    assert len(read_csv(f"name,geom\n{rows}".encode())) == MAX_FEATURES + 1
    assert (
        len(read_geojson(json.dumps(collection).encode())) == MAX_FEATURES + 1
    )
