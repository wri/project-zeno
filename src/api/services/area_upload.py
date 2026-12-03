"""Parse uploaded area files into features for ``custom_areas`` rows.

An upload creates one custom area per feature, so this module's output is a
list of ``ParsedFeature``: a name, one GeoJSON geometry string ready for the
``custom_areas.geometries`` list, and the remaining attributes as properties.

Parsing has two stages. A reader per format (``read_csv``,
``read_shapefile_zip``, ``read_geojson``) only decodes the file into
``RawFeature``s: a WGS84 geometry, the attributes, and the feature's position.
Every rule (names, geometry checks, the feature cap, error wording) lives in
one shared step, ``validate_features``, so a rule changes in one place for
every format, and a new format needs only a reader.

An invalid shape (a bow tie, say) is repaired, not refused, and the repaired
shape is what is stored and analysed.

Validation is all-or-nothing. Every invalid row is collected into one
``UploadValidationError``, indexed by data-row number, and nothing is created.
"""

import csv
import datetime
import io
import itertools
import json
import math
import os
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

import shapely
import shapely.wkt
from pyproj import Geod
from shapely.errors import ShapelyError
from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_FEATURES = 500
# A zip is read in full before the feature cap applies, so the compressed size
# alone does not bound the work. 20x the upload cap leaves room for the sidecar
# files, which compress well, without admitting a gigabyte expansion.
MAX_UNCOMPRESSED_BYTES = 20 * MAX_UPLOAD_BYTES

# csv defaults to a 131072-char field, which one WKT polygon of a few thousand
# vertices exceeds. Raise it to the upload cap, so file size is the only limit.
csv.field_size_limit(MAX_UPLOAD_BYTES)

_AREAL_TYPES = ("Polygon", "MultiPolygon")

MAX_NAME_LENGTH = 100
# How a feature with no name is named, as the requirements endpoint shows it.
NAME_FALLBACK = "<file name> <n>"
# The most one area may cover, measured on the WGS84 ellipsoid: 1,000,000 ha.
# There is no minimum.
MAX_AREA_KM2 = 10_000
# Not deferred like geopandas: mosaic.py already loads pyproj at API start.
_GEOD = Geod(ellps="WGS84")
# Both readers that can see an open ring report it in the same words.
_UNCLOSED = "boundary is not closed"
# Every area's properties hold this key, written by GNW, not by the user: where
# the area came from. A user attribute of the same name moves to _gnw_user.
GNW_PROPERTY = "_gnw"


# RFC 7946 GeoJSON is always WGS84 lon/lat and has no ``crs`` member. The
# obsolete 2008 spec allowed one; accept it only when it names WGS84, so a
# projected file is refused instead of stored at the wrong place.
_WGS84_CRS_NAMES = {
    "urn:ogc:def:crs:OGC:1.3:CRS84",
    "urn:ogc:def:crs:OGC::CRS84",
    "urn:ogc:def:crs:EPSG::4326",
    "EPSG:4326",
    "OGC:CRS84",
}

# Reprojecting to WGS84 can land a coordinate a hair outside the valid range —
# 180.0000001 for a file that was correct. This slack covers our own float drift
# and stays far below the thousands a genuinely projected coordinate is off by.
# The CSV path takes the user's numbers as given and gets no slack.
_REPROJECTION_TOLERANCE = 1e-6


@dataclass(frozen=True)
class RawFeature:
    """One feature as a reader found it, before any rule is applied."""

    index: int  # 1-based position in the file, used in error messages.
    properties: dict  # Every attribute, the name among them.
    geometry: Optional[BaseGeometry] = None  # WGS84; None if missing.
    # Why the reader could not build the geometry; the name is still checked.
    geometry_error: Optional[str] = None
    # Why the reader could not read the feature at all; nothing else is checked.
    read_error: Optional[str] = None


@dataclass(frozen=True)
class ParsedFeature:
    name: str
    geometry: str  # GeoJSON string of one Polygon or MultiPolygon.
    properties: dict  # The file's attributes, plus GNW_PROPERTY.
    repaired: bool  # True if the file's shape was invalid and was fixed.
    area_km2: float  # Geodesic area of the stored shape.


class UploadValidationError(ValueError):
    """Invalid upload content. ``errors`` holds row-indexed messages."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _require_column(fieldnames: Sequence[str], wanted: str) -> str:
    """Return the one header matching *wanted* case-insensitively."""
    matches = [
        f for f in fieldnames if f is not None and f.strip().lower() == wanted
    ]
    if not matches:
        raise UploadValidationError([f"missing required column: {wanted}"])
    if len(matches) > 1:
        raise UploadValidationError([f"duplicate column: {wanted}"])
    return matches[0]


def _check_geometry(geom, tolerance: float = 0.0) -> None:
    """Require a non-empty areal WGS84 geometry, or raise ValueError.

    *tolerance* widens the coordinate bounds, for geometries this module
    reprojected itself.
    """
    if geom.geom_type not in _AREAL_TYPES:
        raise ValueError(
            f"geometry must be a Polygon or MultiPolygon, got {geom.geom_type}"
        )
    if geom.is_empty:
        raise ValueError("geometry is empty")
    minx, miny, maxx, maxy = geom.bounds
    if (
        minx < -180 - tolerance
        or maxx > 180 + tolerance
        or miny < -90 - tolerance
        or maxy > 90 + tolerance
    ):
        raise ValueError(
            "coordinates out of range; geom must be WGS84 lon/lat degrees"
        )


def _repair(geom: BaseGeometry) -> tuple[BaseGeometry, bool]:
    """Return *geom* in 2D and valid, and whether it had to be fixed.

    An invalid polygon is rebuilt from its area, dropping parts that collapse
    to lines or points; one that is all collapse comes back empty, which is an
    error. Non-areal shapes are left for ``_check_geometry`` to refuse.
    """
    geom = shapely.force_2d(geom)
    if geom.geom_type not in _AREAL_TYPES or geom.is_valid:
        return geom, False
    # "structure" keeps only polygons and fills an area the outline covers
    # twice. It differs on purpose from the default ST_MakeValid in
    # CUSTOM_AREA_GEOM_SQL, which only ever sees shapes already valid here.
    geom = shapely.make_valid(geom, method="structure", keep_collapsed=False)
    if geom.is_empty:
        raise ValueError("geometry is invalid and could not be repaired")
    return geom, True


def _area_km2(geom: BaseGeometry) -> float:
    """Return the geodesic area of a valid polygonal *geom*, in km².

    pyproj adds a hole that winds the same way as its outer ring, and lets
    parts wound opposite ways cancel out, so the rings are oriented first.
    """
    area_m2, _ = _GEOD.geometry_area_perimeter(shapely.orient_polygons(geom))
    return abs(area_m2) / 1e6


def _feature_name_key(properties: dict) -> Optional[str]:
    """Return the one property key matching ``name`` case-insensitively."""
    matches = [k for k in properties if k.strip().lower() == "name"]
    if len(matches) > 1:
        raise ValueError("duplicate property: name")
    return matches[0] if matches else None


def _fallback_name(filename: str, index: int) -> str:
    """Name an unnamed feature after its file and position: ``plots 3``.

    A file name that is blank once its extension is gone gives ``area 3``.
    """
    stem = Path(filename).stem.strip() or "area"
    suffix = f" {index}"
    # Cut the file name, not the position, so names stay distinct.
    return stem[: MAX_NAME_LENGTH - len(suffix)].rstrip() + suffix


def _free_key(properties: dict, key: str) -> str:
    """Return *key*, or the first of ``key_2``, ``key_3``... not in use."""
    candidate, n = key, 1
    while candidate in properties:
        n += 1
        candidate = f"{key}_{n}"
    return candidate


def validate_features(
    features: Sequence[RawFeature],
    *,
    label: str,
    filename: str,
    tolerance: float = 0.0,
) -> list[ParsedFeature]:
    """Apply every upload rule to *features*, the one step all formats share.

    *label* names a feature in errors (``"row"`` for CSV, ``"feature"``
    otherwise), *filename* names features that have no name, and *tolerance*
    widens the coordinate bounds for geometries a reader reprojected. Only the
    first ``MAX_FEATURES`` are checked; past that the file is refused, keeping
    the errors already found. Raises ``UploadValidationError`` with every
    problem, or returns one ``ParsedFeature`` per feature.
    """
    parsed: list[ParsedFeature] = []
    errors: list[str] = []
    for feature in features[:MAX_FEATURES]:
        prefix = f"{label} {feature.index}"
        if feature.read_error:
            errors.append(f"{prefix}: {feature.read_error}")
            continue
        try:
            name_key = _feature_name_key(feature.properties)
        except ValueError as exc:
            errors.append(f"{prefix}: {exc}")
            continue
        name_value = feature.properties.get(name_key) if name_key else None
        name = str(name_value).strip() if name_value is not None else ""
        name = (
            name[:MAX_NAME_LENGTH].rstrip()
            if name
            else _fallback_name(filename, feature.index)
        )

        geom = feature.geometry
        try:
            if feature.geometry_error:
                raise ValueError(feature.geometry_error)
            if geom is None:
                raise ValueError("geometry is missing")
            # Taken before any check or repair, so it records what the file
            # held, not what is stored.
            source_geometry_type = geom.geom_type
            geom, repaired = _repair(geom)
            _check_geometry(geom, tolerance=tolerance)
            area_km2 = _area_km2(geom)
            if area_km2 > MAX_AREA_KM2:
                # Rounded up, so an area just over never reads as the limit.
                raise ValueError(
                    f"area is {math.ceil(area_km2 * 100):,} ha; the limit is "
                    f"{MAX_AREA_KM2 * 100:,} ha ({MAX_AREA_KM2:,} km²)"
                )
        except ValueError as exc:
            errors.append(f"{prefix}: {exc}")
            continue

        if errors:
            continue
        properties = {
            k: v for k, v in feature.properties.items() if k != name_key
        }
        if GNW_PROPERTY in properties:
            properties[_free_key(properties, f"{GNW_PROPERTY}_user")] = (
                properties.pop(GNW_PROPERTY)
            )
        properties[GNW_PROPERTY] = {
            "filename": filename,
            "feature_index": feature.index,
            "source_geometry_type": source_geometry_type,
            "repaired": repaired,
        }
        parsed.append(
            ParsedFeature(
                name=name,
                geometry=json.dumps(mapping(geom)),
                properties=properties,
                repaired=repaired,
                area_km2=area_km2,
            )
        )

    if len(features) > MAX_FEATURES:
        errors.append(f"too many {label}s; the limit is {MAX_FEATURES}")
    if errors:
        raise UploadValidationError(errors)
    return parsed


def read_csv(data: bytes) -> list[RawFeature]:
    """Read a CSV upload: one feature per data row, numbered from 1.

    Required column (case-insensitive): ``geom``, holding WKT in WGS84
    lon/lat. A ``name`` column is optional. Every column but ``geom`` is kept,
    as a string.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UploadValidationError(["file is not valid UTF-8"])

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise UploadValidationError(["file is empty"])
    geom_col = _require_column(reader.fieldnames, "geom")

    features: list[RawFeature] = []
    index = 0
    try:
        # One row past the cap is enough for validate_features to refuse the
        # file, so the rest is never parsed.
        rows = itertools.islice(reader, MAX_FEATURES + 1)
        for index, row in enumerate(rows, start=1):
            # A row with more fields than the header puts them under None.
            properties = {
                k: v for k, v in row.items() if k is not None and k != geom_col
            }
            wkt_value = (row.get(geom_col) or "").strip()
            geom, geometry_error = None, None
            if not wkt_value:
                geometry_error = "geom is empty"
            else:
                try:
                    geom = shapely.wkt.loads(wkt_value)
                except (ShapelyError, ValueError, TypeError) as exc:
                    geometry_error = (
                        _UNCLOSED
                        if "closed linestring" in str(exc)
                        else f"invalid WKT ({exc})"
                    )
            features.append(
                RawFeature(index, properties, geom, geometry_error)
            )
    except csv.Error as exc:
        # csv.Error is not a ValueError, so an unhandled one would escape the
        # router's UploadValidationError handler as a 500.
        features.append(
            RawFeature(
                index + 1, {}, read_error=f"could not read the row ({exc})"
            )
        )

    if not features:
        raise UploadValidationError(["file has no data rows"])
    return features


def parse_csv(data: bytes, filename: str) -> list[ParsedFeature]:
    """Parse a CSV upload. Errors count data rows from 1, after the header."""
    return validate_features(read_csv(data), label="row", filename=filename)


def _to_jsonable(value):
    """Coerce a shapefile attribute value to a JSON-storable value."""
    import numpy
    import pandas

    if value is None or pandas.isna(value):
        return None
    if isinstance(value, numpy.generic):
        value = value.item()
    if isinstance(value, (pandas.Timestamp, datetime.date)):
        return value.isoformat()
    if isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def _check_uncompressed_size(data: bytes) -> None:
    """Reject a zip whose members expand past ``MAX_UNCOMPRESSED_BYTES``.

    This trusts the sizes in the zip's own headers, which a crafted archive can
    understate. GDAL does the real decompression, so bounding it exactly would
    mean decompressing twice; the header check stops an honest oversized file.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except Exception as exc:
        # A truncated or crafted archive raises OSError/ValueError as readily as
        # BadZipFile, and any of them would escape the router's handler as a 500.
        raise UploadValidationError([f"could not read the zip file: {exc}"])
    if total > MAX_UNCOMPRESSED_BYTES:
        raise UploadValidationError(
            [
                f"zip contents expand to {total // (1024 * 1024)} MB; "
                f"the limit is {MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB"
            ]
        )


def read_shapefile_zip(data: bytes) -> list[RawFeature]:
    """Read a zipped-shapefile upload: one feature per shape, numbered from 1.

    The zip must include the ``.prj``; geometries are reprojected to WGS84. A
    ``name`` attribute is optional. Every attribute is kept, coerced to JSON.
    """
    import geopandas  # Deferred: keeps the API import path light.

    _check_uncompressed_size(data)

    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "upload.zip")
        with open(path, "wb") as handle:
            handle.write(data)
        try:
            gdf = geopandas.read_file(path)
        except Exception as exc:
            raise UploadValidationError(
                [f"could not read the shapefile: {exc}"]
            )

    if "geometry" not in gdf.columns:
        raise UploadValidationError(["shapefile has no geometry"])
    if gdf.crs is None:
        raise UploadValidationError(
            ["shapefile has no .prj, so the CRS is unknown; include the .prj"]
        )
    if len(gdf) == 0:
        raise UploadValidationError(["shapefile has no features"])
    # One feature past the cap is enough for validate_features to refuse it.
    gdf = gdf.head(MAX_FEATURES + 1)
    try:
        gdf = gdf.to_crs(4326)
    except Exception as exc:
        # A local or engineering CRS, or a transform needing a PROJ grid that
        # is not installed, raises out of pyproj rather than as a ValueError.
        raise UploadValidationError(
            [f"could not reproject the shapefile to WGS84: {exc}"]
        )

    return [
        RawFeature(
            index,
            {
                col: _to_jsonable(row[col])
                for col in gdf.columns
                if col != "geometry"
            },
            row.geometry,
        )
        for index, (_, row) in enumerate(gdf.iterrows(), start=1)
    ]


def parse_shapefile_zip(data: bytes, filename: str) -> list[ParsedFeature]:
    """Parse a zipped-shapefile upload. Errors count features from 1."""
    return validate_features(
        read_shapefile_zip(data),
        label="feature",
        filename=filename,
        tolerance=_REPROJECTION_TOLERANCE,
    )


def _rings_closed(geometry: dict) -> bool:
    """True unless a GeoJSON polygon ring's last point differs from its first.

    Empty rings and non-polygon types pass; later checks refuse them.
    """
    coordinates = geometry.get("coordinates") or []
    polygons = {"Polygon": [coordinates], "MultiPolygon": coordinates}
    rings = itertools.chain.from_iterable(polygons.get(geometry["type"], []))
    return all(not ring or ring[0] == ring[-1] for ring in rings)


def read_geojson(data: bytes) -> list[RawFeature]:
    """Read a GeoJSON upload: one feature per ``Feature``, numbered from 1.

    The file is a ``FeatureCollection`` or a single ``Feature`` in WGS84
    lon/lat. Every property is kept unchanged.
    """
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise UploadValidationError(["file is not valid UTF-8"])
    except json.JSONDecodeError as exc:
        raise UploadValidationError([f"file is not valid JSON ({exc})"])

    if not isinstance(document, dict):
        raise UploadValidationError(
            ["file must be a GeoJSON FeatureCollection or Feature"]
        )

    crs = document.get("crs")
    if crs is not None:
        crs_props = crs.get("properties") if isinstance(crs, dict) else None
        crs_name = (
            crs_props.get("name") if isinstance(crs_props, dict) else None
        )
        if crs_name not in _WGS84_CRS_NAMES:
            raise UploadValidationError(
                [
                    f"unsupported crs {crs_name or json.dumps(crs)}; "
                    "GeoJSON must be WGS84 lon/lat"
                ]
            )

    if document.get("type") == "FeatureCollection":
        raw_features = document.get("features")
        if not isinstance(raw_features, list):
            raise UploadValidationError(["features must be a list"])
    elif document.get("type") == "Feature":
        raw_features = [document]
    else:
        raise UploadValidationError(
            ["file must be a GeoJSON FeatureCollection or Feature"]
        )

    if not raw_features:
        raise UploadValidationError(["file has no features"])
    features: list[RawFeature] = []
    # One feature past the cap is enough for validate_features to refuse it.
    for index, raw in enumerate(raw_features[: MAX_FEATURES + 1], start=1):
        if not isinstance(raw, dict) or raw.get("type") != "Feature":
            features.append(
                RawFeature(index, {}, read_error="not a GeoJSON Feature")
            )
            continue
        properties = raw.get("properties") or {}
        if not isinstance(properties, dict):
            features.append(
                RawFeature(
                    index, {}, read_error="properties must be an object"
                )
            )
            continue
        geom, geometry_error = None, None
        raw_geometry = raw.get("geometry")
        if raw_geometry is not None:
            try:
                geom = shape(raw_geometry)
            except Exception as exc:
                # shapely raises a spread of types for malformed input
                # (KeyError, IndexError, TypeError, GEOSException, ...).
                geometry_error = f"invalid geometry ({exc})"
            # shape() closes an open ring without a word, so check the file's
            # own coordinates; they are well formed if shape() read them.
            if geom is not None and not _rings_closed(raw_geometry):
                geom, geometry_error = None, _UNCLOSED
        features.append(RawFeature(index, properties, geom, geometry_error))
    return features


def parse_geojson(data: bytes, filename: str) -> list[ParsedFeature]:
    """Parse a GeoJSON upload. Errors count features from 1."""
    return validate_features(
        read_geojson(data), label="feature", filename=filename
    )


@dataclass(frozen=True)
class UploadFormat:
    """One accepted file format: how the API describes it, and its parser.

    ``parse`` runs the format's reader, then ``validate_features``.
    """

    label: str
    extensions: tuple[str, ...]  # Lowercase, with the dot.
    note: str  # Where names come from and which coordinates are accepted.
    parse: Callable[[bytes, str], list[ParsedFeature]]


# Every accepted format. The upload picks its parser here, and the
# requirements endpoint lists this same table, so the two cannot drift apart.
# Keep the notes parallel: what the file holds, where names come from, and
# which coordinates are accepted.
FORMATS = (
    UploadFormat(
        "CSV",
        (".csv",),
        "UTF-8, with WKT shapes in a geom column. Names come from an "
        "optional name column. Coordinates must be WGS84 lon/lat.",
        parse_csv,
    ),
    UploadFormat(
        "Zipped shapefile",
        (".zip",),
        "A .zip holding the shapefile and its .prj. Names come from an "
        "optional name attribute. Any coordinate system is reprojected to "
        "WGS84.",
        parse_shapefile_zip,
    ),
    UploadFormat(
        "GeoJSON",
        (".geojson", ".json"),
        "A FeatureCollection or a single Feature. Names come from an "
        "optional name property. Coordinates must be WGS84 lon/lat.",
        parse_geojson,
    ),
)
FORMAT_BY_EXTENSION = {ext: f for f in FORMATS for ext in f.extensions}
