"""Tests for ``POST /api/custom_areas/upload`` with a CSV file.

Each uploaded feature becomes a regular custom area, so these tests assert the
whole chain: the ``custom_areas`` rows, the shared ``upload_batch_id``, the
mirror into ``aois``, search through ``GET /api/aois``, and owner scoping.
"""

import csv
import io
import json
import math

import pytest
from shapely.geometry import shape
from sqlalchemy import text

from src.api.services.area_upload import (
    MAX_AREA_KM2,
    MAX_FEATURES,
    MAX_UNCOMPRESSED_BYTES,
    MAX_UPLOAD_BYTES,
    _fallback_name,
)
from tests.conftest import async_session_maker

AUTH = {"Authorization": "Bearer abc123"}

# Sample shapes are 0.1° squares (about 120 km²), well under MAX_AREA_KM2.
_SQUARE = "POLYGON ((30 10, 30 10.1, 30.1 10.1, 30.1 10, 30 10))"
_MULTI = "MULTIPOLYGON (((5 5, 5 5.1, 5.1 5.1, 5.1 5, 5 5)))"


def _dense_ring_wkt(vertices=8000):
    """A circle whose WKT is longer than csv's default field limit.

    An administrative boundary of a few thousand vertices is ordinary, and its
    WKT runs past the 131072-char default that ``parse_csv`` has to raise.
    """
    step = 2 * math.pi / vertices
    points = [
        f"{30 + 0.5 * math.cos(i * step):.10f} "
        f"{10 + 0.5 * math.sin(i * step):.10f}"
        for i in range(vertices)
    ]
    points.append(points[0])
    return f"POLYGON (({', '.join(points)}))"


def _csv(rows, header=("name", "geom")):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode()


async def _upload(client, content, filename="areas.csv"):
    return await client.post(
        "/api/custom_areas/upload",
        files={"file": (filename, content, "text/csv")},
        headers=AUTH,
    )


def _user_properties(properties):
    """An area's properties without the _gnw object GNW adds to each."""
    return {k: v for k, v in properties.items() if k != "_gnw"}


async def _counts():
    async with async_session_maker() as session:
        areas = await session.scalar(text("SELECT count(*) FROM custom_areas"))
        aois = await session.scalar(
            text("SELECT count(*) FROM aois WHERE source = 'custom'")
        )
    return areas, aois


@pytest.mark.asyncio
async def test_upload_creates_areas_and_mirrors(
    auth_override, client, user_ds
):
    auth_override("test-user-wri")
    content = _csv(
        [
            ("Upland North", _SQUARE, "Kivu", "7"),
            ("Upland South", _MULTI, "Ituri", ""),
        ],
        header=("name", "geom", "region", "code"),
    )

    res = await _upload(client, content)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["upload_batch_id"]
    assert [a["name"] for a in body["areas"]] == [
        "Upland North",
        "Upland South",
    ]

    # The rows are regular custom areas, newest first in the list.
    res = await client.get("/api/custom_areas", headers=AUTH)
    listed = res.json()
    assert len(listed) == 2
    by_name = {a["name"]: a for a in listed}
    assert (
        by_name["Upland North"]["upload_batch_id"] == (body["upload_batch_id"])
    )
    assert (
        by_name["Upland South"]["upload_batch_id"] == (body["upload_batch_id"])
    )
    assert by_name["Upland North"]["properties"] == {
        "region": "Kivu",
        "code": "7",
        "_gnw": {
            "filename": "areas.csv",
            "feature_index": 1,
            "source_geometry_type": "Polygon",
            "repaired": False,
        },
    }
    assert by_name["Upland South"]["properties"]["_gnw"] == {
        "filename": "areas.csv",
        "feature_index": 2,
        "source_geometry_type": "MultiPolygon",
        "repaired": False,
    }
    assert by_name["Upland North"]["geometries"][0]["type"] == "Polygon"
    assert by_name["Upland South"]["geometries"][0]["type"] == "MultiPolygon"

    # The mirror projects each row, with its properties.
    async with async_session_maker() as session:
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT name, properties, "
                        "ST_GeometryType(geometry) AS gtype "
                        "FROM aois WHERE source = 'custom' ORDER BY name"
                    )
                )
            )
            .mappings()
            .all()
        )
    assert [r["name"] for r in rows] == ["Upland North", "Upland South"]
    assert _user_properties(rows[0]["properties"]) == {
        "region": "Kivu",
        "code": "7",
    }
    assert all(r["gtype"] == "ST_MultiPolygon" for r in rows)

    # The owner finds the areas through search; another user does not.
    res = await client.get("/api/aois?name=Upland&source=custom", headers=AUTH)
    assert {r["name"] for r in res.json()} == {
        "Upland North",
        "Upland South",
    }

    auth_override("test-user-ds")
    res = await client.get("/api/aois?name=Upland&source=custom", headers=AUTH)
    assert res.json() == []
    res = await client.get("/api/custom_areas", headers=AUTH)
    assert res.json() == []


@pytest.mark.asyncio
async def test_drawn_area_has_no_batch_id(auth_override, client):
    auth_override("test-user-wri")
    res = await client.post(
        "/api/custom_areas",
        json={
            "name": "Drawn",
            "geometries": [
                {
                    "type": "Polygon",
                    "coordinates": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]],
                }
            ],
        },
        headers=AUTH,
    )
    assert res.status_code == 200, res.text

    res = await client.get("/api/custom_areas", headers=AUTH)
    assert res.json()[0]["upload_batch_id"] is None
    assert res.json()[0]["properties"] is None


@pytest.mark.asyncio
async def test_item_endpoints_return_properties_and_batch_id(
    auth_override, client
):
    """GET-by-id and PATCH must carry the upload fields, as the list does.

    Both build their response by hand rather than serializing the row, so they
    are the two places a new column silently reads back as null. A client that
    stores the PATCH response would otherwise lose both fields on a rename.
    """
    auth_override("test-user-wri")
    content = _csv(
        [("Upland North", _SQUARE, "Kivu")],
        header=("name", "geom", "region"),
    )
    res = await _upload(client, content)
    assert res.status_code == 200, res.text
    batch_id = res.json()["upload_batch_id"]
    area_id = res.json()["areas"][0]["id"]

    res = await client.get(f"/api/custom_areas/{area_id}", headers=AUTH)
    assert res.status_code == 200, res.text
    assert res.json()["upload_batch_id"] == batch_id
    assert _user_properties(res.json()["properties"]) == {"region": "Kivu"}

    res = await client.patch(
        f"/api/custom_areas/{area_id}",
        json={"name": "Renamed"},
        headers=AUTH,
    )
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Renamed"
    assert res.json()["upload_batch_id"] == batch_id
    assert _user_properties(res.json()["properties"]) == {"region": "Kivu"}


@pytest.mark.asyncio
async def test_item_endpoints_null_upload_fields_for_drawn_areas(
    auth_override, client
):
    """The same two endpoints report a drawn area's fields as null, not absent."""
    auth_override("test-user-wri")
    res = await client.post(
        "/api/custom_areas",
        json={
            "name": "Drawn",
            "geometries": [
                {
                    "type": "Polygon",
                    "coordinates": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]],
                }
            ],
        },
        headers=AUTH,
    )
    area_id = res.json()["id"]

    res = await client.get(f"/api/custom_areas/{area_id}", headers=AUTH)
    assert res.json()["upload_batch_id"] is None
    assert res.json()["properties"] is None

    res = await client.patch(
        f"/api/custom_areas/{area_id}",
        json={"name": "Renamed"},
        headers=AUTH,
    )
    assert res.json()["upload_batch_id"] is None
    assert res.json()["properties"] is None


@pytest.mark.asyncio
async def test_upload_missing_geom_column(auth_override, client):
    auth_override("test-user-wri")
    res = await _upload(client, _csv([("Area", "x")], header=("name", "wkt")))
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == ["missing required column: geom"]


@pytest.mark.asyncio
async def test_csv_without_a_name_column_is_named_after_the_file(
    auth_override, client
):
    auth_override("test-user-wri")
    content = _csv(
        [(_SQUARE, "Kivu"), (_MULTI, "Ituri")], header=("geom", "region")
    )

    res = await _upload(client, content, "Field Plots.csv")
    assert res.status_code == 200, res.text
    assert [a["name"] for a in res.json()["areas"]] == [
        "Field Plots 1",
        "Field Plots 2",
    ]


@pytest.mark.asyncio
async def test_csv_blank_name_on_one_row_falls_back_to_the_file_name(
    auth_override, client
):
    auth_override("test-user-wri")
    content = _csv([("North", _SQUARE), ("  ", _MULTI)])

    res = await _upload(client, content, "areas.csv")
    assert res.status_code == 200, res.text
    assert [a["name"] for a in res.json()["areas"]] == ["North", "areas 2"]


@pytest.mark.asyncio
async def test_csv_with_name_and_NAME_columns_is_one_error_for_the_file(
    auth_override, client
):
    auth_override("test-user-wri")
    content = _csv([("A", "B", _SQUARE)] * 3, header=("name", "NAME", "geom"))

    res = await _upload(client, content)
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == ["duplicate column: name"]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_uppercase_headers_accepted(auth_override, client):
    auth_override("test-user-wri")
    res = await _upload(
        client, _csv([("Area", _SQUARE)], header=("NAME", "GEOM"))
    )
    assert res.status_code == 200, res.text


@pytest.mark.asyncio
async def test_upload_bad_rows_report_each_and_create_nothing(
    auth_override, client
):
    auth_override("test-user-wri")
    content = _csv(
        [
            ("Bad WKT", "POLYGON((oops"),
            ("A Point", "POINT (30 10)"),
            ("Good", _SQUARE),
        ]
    )

    res = await _upload(client, content)
    assert res.status_code == 422
    errors = res.json()["detail"]["errors"]
    assert len(errors) == 2
    assert errors[0].startswith("row 1: invalid WKT")
    assert errors[1] == (
        "row 2: geometry must be a Polygon or MultiPolygon, got Point"
    )

    # All-or-nothing: the good row must not survive the bad ones.
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_projected_coordinates_rejected(auth_override, client):
    auth_override("test-user-wri")
    projected = (
        "POLYGON ((500000 4649776, 500000 4650776, "
        "501000 4650776, 500000 4649776))"
    )
    res = await _upload(client, _csv([("Projected", projected)]))
    assert res.status_code == 422
    assert "WGS84" in res.json()["detail"]["errors"][0]


@pytest.mark.asyncio
async def test_upload_empty_and_header_only_files(auth_override, client):
    auth_override("test-user-wri")
    res = await _upload(client, b"")
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == ["file is empty"]

    res = await _upload(client, _csv([]))
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == ["file has no data rows"]


@pytest.mark.asyncio
async def test_upload_too_many_rows(auth_override, client):
    auth_override("test-user-wri")
    rows = [(f"Area {i}", _SQUARE) for i in range(MAX_FEATURES + 1)]
    res = await _upload(client, _csv(rows))
    assert res.status_code == 422
    assert "limit is" in res.json()["detail"]["errors"][0]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_too_many_rows_keeps_the_row_errors(
    auth_override, client
):
    """The row cap does not swallow the errors already collected."""
    auth_override("test-user-wri")
    rows = [("Bad WKT", "POLYGON((oops")] + [
        (f"Area {i}", _SQUARE) for i in range(MAX_FEATURES)
    ]
    res = await _upload(client, _csv(rows))
    assert res.status_code == 422
    errors = res.json()["detail"]["errors"]
    assert errors[0].startswith("row 1: invalid WKT")
    assert errors[-1] == f"too many rows; the limit is {MAX_FEATURES}"
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_accepts_wkt_past_the_csv_field_default(
    auth_override, client
):
    """A dense boundary is accepted; only the file size caps a field."""
    auth_override("test-user-wri")
    wkt = _dense_ring_wkt()
    assert len(wkt) > 131072
    res = await _upload(client, _csv([("Dense Ring", wkt)]))
    assert res.status_code == 200, res.text
    assert await _counts() == (1, 1)


@pytest.mark.asyncio
async def test_upload_csv_read_failure_is_a_422(auth_override, client):
    """A csv-level read failure is reported, not raised as a 500."""
    auth_override("test-user-wri")
    previous = csv.field_size_limit(10)
    try:
        res = await _upload(client, _csv([("Area", _SQUARE)]))
    finally:
        csv.field_size_limit(previous)
    assert res.status_code == 422
    assert "could not read the row" in res.json()["detail"]["errors"][0]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_rejects_unsupported_extension(auth_override, client):
    auth_override("test-user-wri")
    res = await _upload(client, _csv([("Area", _SQUARE)]), "areas.txt")
    assert res.status_code == 415
    # Built from the formats table, naming each format, not just its suffix.
    assert res.json()["detail"] == (
        "unsupported file type; upload a CSV (.csv), Zipped shapefile (.zip) "
        "or GeoJSON (.geojson, .json) file"
    )


class _InfoLogger:
    """Collect each info line as (event, fields). Every other call does nothing.

    The router's logger is swapped rather than using structlog's
    capture_logs, which misses a logger cached on its first use.
    """

    def __init__(self):
        self.lines = []

    def info(self, event, **fields):
        self.lines.append((event, fields))

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def _log_line(fmt, file_bytes, outcome, areas=0, repaired=0, errors=0):
    return {
        "format": fmt,
        "file_bytes": file_bytes,
        "areas": areas,
        "repaired": repaired,
        "outcome": outcome,
        "errors": errors,
    }


@pytest.mark.asyncio
async def test_every_upload_logs_one_line(auth_override, client, monkeypatch):
    from src.api.routers import custom_areas

    log = _InfoLogger()
    monkeypatch.setattr(custom_areas, "logger", log)
    auth_override("test-user-wri")
    bow_tie = "POLYGON ((30 10, 31 11, 31 10, 30 11, 30 10))"
    good = _csv([("A", _SQUARE), ("B", bow_tie)])
    bad = _csv([("C", "POINT (1 2)"), ("D", "POINT (3 4)")])
    huge = b"a" * (MAX_UPLOAD_BYTES + 1)

    await _upload(client, good)
    await _upload(client, bad)
    await _upload(client, good, "areas.txt")
    await _upload(client, huge)

    uploads = [fields for event, fields in log.lines if event == "area_upload"]
    assert uploads == [
        _log_line(".csv", len(good), "created", areas=2, repaired=1),
        _log_line(".csv", len(bad), "rejected", errors=2),
        _log_line(".txt", len(good), "rejected", errors=1),
        _log_line(".csv", len(huge), "rejected", errors=1),
    ]


@pytest.mark.asyncio
async def test_a_failed_save_is_logged(auth_override, client, monkeypatch):
    """A database failure is still a 500, but it is not lost from the log."""
    from src.api.routers import custom_areas

    async def broken_mirror(*args, **kwargs):
        raise RuntimeError("database went away")

    log = _InfoLogger()
    monkeypatch.setattr(custom_areas, "logger", log)
    monkeypatch.setattr(custom_areas, "upsert_custom_aoi", broken_mirror)
    auth_override("test-user-wri")
    content = _csv([("A", _SQUARE)])

    res = await _upload(client, content)
    assert res.status_code == 500

    uploads = [fields for event, fields in log.lines if event == "area_upload"]
    assert uploads == [_log_line(".csv", len(content), "failed", errors=1)]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_rejects_oversize_file(auth_override, client):
    auth_override("test-user-wri")
    res = await _upload(client, b"a" * (MAX_UPLOAD_BYTES + 1))
    assert res.status_code == 413
    assert await _counts() == (0, 0)


# ---------------------------------------------------------------------------
# Zipped shapefile uploads
# ---------------------------------------------------------------------------


def _shapefile_zip(gdf, drop_prj=False, prj_text=None):
    """Write *gdf* to a shapefile in a temp dir and zip every sidecar file.

    *prj_text* replaces the generated ``.prj``, which is how a file with a CRS
    that cannot be reprojected is built.
    """
    import os
    import tempfile
    import zipfile

    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmpdir:
        gdf.to_file(os.path.join(tmpdir, "areas.shp"))
        if drop_prj:
            os.remove(os.path.join(tmpdir, "areas.prj"))
        elif prj_text is not None:
            with open(os.path.join(tmpdir, "areas.prj"), "w") as handle:
                handle.write(prj_text)
        with zipfile.ZipFile(buf, "w") as archive:
            for entry in sorted(os.listdir(tmpdir)):
                archive.write(os.path.join(tmpdir, entry), entry)
    return buf.getvalue()


# An engineering CRS: pyproj reads it, but it has no path to WGS84.
_LOCAL_CRS_PRJ = (
    'LOCAL_CS["Engineering CRS",LOCAL_DATUM["Local Datum",0],'
    'UNIT["metre",1.0],AXIS["X",EAST],AXIS["Y",NORTH]]'
)


def _square(minx, miny):
    from shapely.geometry import Polygon

    return Polygon(
        [
            (minx, miny),
            (minx, miny + 0.1),
            (minx + 0.1, miny + 0.1),
            (minx + 0.1, miny),
        ]
    )


async def _upload_zip(client, content, filename="areas.zip"):
    return await client.post(
        "/api/custom_areas/upload",
        files={"file": (filename, content, "application/zip")},
        headers=AUTH,
    )


@pytest.mark.asyncio
async def test_shapefile_upload_creates_areas_and_mirrors(
    auth_override, client
):
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {
            "name": ["Shape North", "Shape South"],
            "region": ["Kivu", "Ituri"],
            "geometry": [_square(30, 10), _square(5, 5)],
        },
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf))
    assert res.status_code == 200, res.text
    body = res.json()
    assert [a["name"] for a in body["areas"]] == [
        "Shape North",
        "Shape South",
    ]

    res = await client.get("/api/custom_areas", headers=AUTH)
    by_name = {a["name"]: a for a in res.json()}
    assert len(by_name) == 2
    assert _user_properties(by_name["Shape North"]["properties"]) == {
        "region": "Kivu"
    }
    assert (
        by_name["Shape North"]["upload_batch_id"] == (body["upload_batch_id"])
    )

    assert await _counts() == (2, 2)


@pytest.mark.asyncio
async def test_shapefile_uppercase_name_field(auth_override, client):
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"NAME": ["Upper"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf))
    assert res.status_code == 200, res.text
    assert res.json()["areas"][0]["name"] == "Upper"


@pytest.mark.asyncio
async def test_shapefile_without_a_name_attribute_is_named_after_the_file(
    auth_override, client
):
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"region": ["Kivu"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf), "parcels.zip")
    assert res.status_code == 200, res.text
    assert res.json()["areas"][0]["name"] == "parcels 1"


@pytest.mark.asyncio
async def test_shapefile_missing_prj(auth_override, client):
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"name": ["No CRS"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf, drop_prj=True))
    assert res.status_code == 422
    assert ".prj" in res.json()["detail"]["errors"][0]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_shapefile_projected_crs_is_reprojected(auth_override, client):
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"name": ["Projected"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    ).to_crs("EPSG:3857")

    res = await _upload_zip(client, _shapefile_zip(gdf))
    assert res.status_code == 200, res.text

    # The mirror must hold lon/lat again, not Web Mercator meters.
    async with async_session_maker() as session:
        bbox = await session.scalar(
            text("SELECT bbox FROM aois WHERE source = 'custom'")
        )
    assert bbox[0] == pytest.approx(30, abs=1e-6)
    assert bbox[1] == pytest.approx(10, abs=1e-6)


@pytest.mark.asyncio
async def test_shapefile_unprojectable_crs_is_a_422(auth_override, client):
    """A CRS with no path to WGS84 is reported, not raised as a 500."""
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"name": ["Local"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(
        client, _shapefile_zip(gdf, prj_text=_LOCAL_CRS_PRJ)
    )
    assert res.status_code == 422
    assert "could not reproject" in res.json()["detail"]["errors"][0]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_shapefile_zip_expansion_capped(
    auth_override, client, monkeypatch
):
    """A zip is rejected on its uncompressed size, before GDAL reads it."""
    import geopandas as gpd

    from src.api.services import area_upload

    auth_override("test-user-wri")
    monkeypatch.setattr(area_upload, "MAX_UNCOMPRESSED_BYTES", 64)
    gdf = gpd.GeoDataFrame(
        {"name": ["Shape"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf))
    assert res.status_code == 422
    assert "expand to" in res.json()["detail"]["errors"][0]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_upload_zip_that_is_not_a_zip(auth_override, client):
    auth_override("test-user-wri")
    res = await _upload_zip(client, b"not a zip file at all")
    assert res.status_code == 422
    assert "could not read the zip file" in res.json()["detail"]["errors"][0]


@pytest.mark.asyncio
async def test_shapefile_zip_open_failure_is_a_422(
    auth_override, client, monkeypatch
):
    """A zip that fails to open for any reason is a 422, not a 500.

    ``zipfile`` raises OSError or ValueError on some malformed archives, not
    only BadZipFile, and the router only converts UploadValidationError.
    """
    import geopandas as gpd

    from src.api.services import area_upload

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"name": ["Shape"], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )
    content = _shapefile_zip(gdf)

    def boom(*args, **kwargs):
        raise OSError("Bad magic number for central directory")

    monkeypatch.setattr(area_upload.zipfile, "ZipFile", boom)
    res = await _upload_zip(client, content)
    assert res.status_code == 422, res.text
    assert "could not read the zip file" in res.json()["detail"]["errors"][0]
    assert await _counts() == (0, 0)


def test_reprojection_drift_past_the_antimeridian_is_accepted():
    """Our own float drift must not read as a projected coordinate.

    A polygon touching 180 can reproject to 180.0000001, which the bounds
    check would otherwise reject with "geom must be WGS84 lon/lat degrees".
    """
    from shapely.geometry import Polygon

    from src.api.services.area_upload import (
        _REPROJECTION_TOLERANCE,
        _check_geometry,
    )

    drift = _REPROJECTION_TOLERANCE / 2
    nudged = Polygon(
        [
            (179.9, 10.0),
            (179.9, 11.0),
            (180.0 + drift, 11.0),
            (180.0 + drift, 10.0),
        ]
    )
    # Tolerated for a geometry we reprojected...
    _check_geometry(nudged, tolerance=_REPROJECTION_TOLERANCE)
    # ...but the CSV path, which takes the user's own numbers, still rejects it.
    with pytest.raises(ValueError, match="coordinates out of range"):
        _check_geometry(nudged)


def test_projected_shapefile_coordinates_still_rejected():
    """The tolerance must not admit genuinely projected coordinates."""
    from shapely.geometry import Polygon

    from src.api.services.area_upload import (
        _REPROJECTION_TOLERANCE,
        _check_geometry,
    )

    utm_like = Polygon(
        [(500000, 4649776), (500000, 4649777), (500001, 4649777)]
    )
    with pytest.raises(ValueError, match="coordinates out of range"):
        _check_geometry(utm_like, tolerance=_REPROJECTION_TOLERANCE)


@pytest.mark.asyncio
async def test_shapefile_point_geometry_rejected(auth_override, client):
    import geopandas as gpd
    from shapely.geometry import Point

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"name": ["A Point"], "geometry": [Point(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf))
    assert res.status_code == 422
    errors = res.json()["detail"]["errors"]
    assert errors[0] == (
        "feature 1: geometry must be a Polygon or MultiPolygon, got Point"
    )
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_shapefile_attributes_sanitized_to_json(auth_override, client):
    import datetime

    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {
            "name": ["First", "Second"],
            "code": [7.0, None],
            "when": [datetime.date(2026, 1, 15), datetime.date(2026, 2, 2)],
            "geometry": [_square(30, 10), _square(5, 5)],
        },
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf))
    assert res.status_code == 200, res.text

    res = await client.get("/api/custom_areas", headers=AUTH)
    by_name = {a["name"]: a for a in res.json()}
    assert by_name["First"]["properties"]["code"] == 7.0
    assert by_name["Second"]["properties"]["code"] is None
    assert by_name["First"]["properties"]["when"].startswith("2026-01-15")


@pytest.mark.asyncio
async def test_shapefile_empty_name_falls_back_to_the_file_name(
    auth_override, client
):
    import geopandas as gpd

    auth_override("test-user-wri")
    gdf = gpd.GeoDataFrame(
        {"name": [None], "geometry": [_square(30, 10)]},
        crs="EPSG:4326",
    )

    res = await _upload_zip(client, _shapefile_zip(gdf), "Survey Plots.zip")
    assert res.status_code == 200, res.text
    assert res.json()["areas"][0]["name"] == "Survey Plots 1"


@pytest.mark.asyncio
async def test_zip_without_a_shapefile(auth_override, client):
    import zipfile

    auth_override("test-user-wri")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("readme.txt", "not a shapefile")

    res = await _upload_zip(client, buf.getvalue())
    assert res.status_code == 422
    assert "could not read" in res.json()["detail"]["errors"][0]


def test_shapefile_feature_cap():
    import geopandas as gpd

    from src.api.services.area_upload import (
        UploadValidationError,
        parse_shapefile_zip,
        read_shapefile_zip,
    )

    count = MAX_FEATURES + 10
    gdf = gpd.GeoDataFrame(
        {
            "name": [f"Area {i}" for i in range(count)],
            "geometry": [_square(i % 100, i % 50) for i in range(count)],
        },
        crs="EPSG:4326",
    )
    archive = _shapefile_zip(gdf)

    assert len(read_shapefile_zip(archive)) == MAX_FEATURES + 1
    with pytest.raises(UploadValidationError) as excinfo:
        parse_shapefile_zip(archive, "areas.zip")
    assert "limit is" in excinfo.value.errors[0]


@pytest.mark.parametrize("member", ["evil.vrt", "evil.shp"])
def test_shapefile_zip_rejects_vrt_before_gdal(member):
    """A GDAL .vrt (even renamed to .shp) must never be handed to GDAL."""
    import zipfile

    from src.api.services.area_upload import (
        UploadValidationError,
        parse_shapefile_zip,
    )

    vrt = (
        '<OGRVRTDataSource><OGRVRTLayer name="t">'
        "<SrcDataSource>/etc/hosts</SrcDataSource>"
        "</OGRVRTLayer></OGRVRTDataSource>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(member, vrt)

    with pytest.raises(UploadValidationError) as excinfo:
        parse_shapefile_zip(buf.getvalue(), "evil.zip")
    assert "/etc/hosts" not in excinfo.value.errors[0]
    assert excinfo.value.errors[0].startswith("could not read the shapefile:")


def test_shapefile_zip_handles_subdirectory_and_macos_resource_forks():
    import os
    import tempfile
    import zipfile

    import geopandas as gpd

    from src.api.services.area_upload import parse_shapefile_zip

    gdf = gpd.GeoDataFrame(
        {"name": ["Nested"], "geometry": [_square(30, 10)]}, crs="EPSG:4326"
    )
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmpdir:
        gdf.to_file(os.path.join(tmpdir, "areas.shp"))
        with zipfile.ZipFile(buf, "w") as archive:
            for entry in sorted(os.listdir(tmpdir)):
                archive.write(os.path.join(tmpdir, entry), f"folder/{entry}")
            archive.writestr("__MACOSX/folder/._areas.shp", b"appledouble")

    [parsed] = parse_shapefile_zip(buf.getvalue(), "areas.zip")
    assert parsed.name == "Nested"


def test_shapefile_zip_rejects_multiple_shapefiles():
    import os
    import tempfile
    import zipfile

    import geopandas as gpd

    from src.api.services.area_upload import (
        UploadValidationError,
        parse_shapefile_zip,
    )

    gdf = gpd.GeoDataFrame(
        {"name": ["A"], "geometry": [_square(30, 10)]}, crs="EPSG:4326"
    )
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmpdir:
        gdf.to_file(os.path.join(tmpdir, "one.shp"))
        gdf.to_file(os.path.join(tmpdir, "two.shp"))
        with zipfile.ZipFile(buf, "w") as archive:
            for entry in sorted(os.listdir(tmpdir)):
                archive.write(os.path.join(tmpdir, entry), entry)

    with pytest.raises(UploadValidationError) as excinfo:
        parse_shapefile_zip(buf.getvalue(), "two.zip")
    assert excinfo.value.errors == [
        "zip contains multiple shapefiles; upload one shapefile per zip"
    ]


# ---------------------------------------------------------------------------
# GeoJSON uploads
# ---------------------------------------------------------------------------


def _polygon(minx, miny):
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [minx, miny],
                [minx, miny + 0.1],
                [minx + 0.1, miny + 0.1],
                [minx + 0.1, miny],
                [minx, miny],
            ]
        ],
    }


def _feature(properties, geometry):
    return {"type": "Feature", "properties": properties, "geometry": geometry}


def _geojson(*features, **extra):
    return json.dumps(
        {"type": "FeatureCollection", "features": list(features), **extra}
    ).encode()


async def _upload_geojson(client, content, filename="areas.geojson"):
    return await client.post(
        "/api/custom_areas/upload",
        files={"file": (filename, content, "application/geo+json")},
        headers=AUTH,
    )


@pytest.mark.asyncio
async def test_geojson_upload_creates_areas_and_mirrors(auth_override, client):
    auth_override("test-user-wri")
    multi = {
        "type": "MultiPolygon",
        "coordinates": [
            _polygon(5, 5)["coordinates"],
            _polygon(7, 5)["coordinates"],
        ],
    }
    content = _geojson(
        _feature(
            {"Name": "Upland North", "region": "Kivu", "code": 7},
            _polygon(30, 10),
        ),
        _feature({"name": "Upland South", "tags": ["a", "b"]}, multi),
    )

    res = await _upload_geojson(client, content)
    assert res.status_code == 200, res.text
    body = res.json()
    assert [a["name"] for a in body["areas"]] == [
        "Upland North",
        "Upland South",
    ]

    res = await client.get("/api/custom_areas", headers=AUTH)
    by_name = {a["name"]: a for a in res.json()}
    # Properties keep their JSON types; the name property is not repeated.
    assert _user_properties(by_name["Upland North"]["properties"]) == {
        "region": "Kivu",
        "code": 7,
    }
    assert _user_properties(by_name["Upland South"]["properties"]) == {
        "tags": ["a", "b"]
    }
    assert by_name["Upland South"]["geometries"][0]["type"] == "MultiPolygon"
    assert {a["upload_batch_id"] for a in by_name.values()} == {
        body["upload_batch_id"]
    }
    assert await _counts() == (2, 2)


@pytest.mark.asyncio
async def test_geojson_invalid_shape_is_stored_repaired(auth_override, client):
    auth_override("test-user-wri")
    bow_tie = {
        "type": "Polygon",
        "coordinates": [[[30, 10], [31, 11], [31, 10], [30, 11], [30, 10]]],
    }
    content = _geojson(
        _feature({"name": "Bow tie"}, bow_tie),
        _feature({"name": "Square"}, _polygon(5, 5)),
    )

    res = await _upload_geojson(client, content)
    assert res.status_code == 200, res.text
    assert [a["repaired"] for a in res.json()["areas"]] == [True, False]

    res = await client.get("/api/custom_areas", headers=AUTH)
    stored = {a["name"]: a for a in res.json()}["Bow tie"]
    # Analysis reads these stored geometries, so it gets the repaired shape.
    geometry = shape(stored["geometries"][0])
    assert geometry.is_valid
    assert geometry.geom_type == "MultiPolygon"
    assert stored["properties"]["_gnw"]["repaired"] is True
    assert stored["properties"]["_gnw"]["source_geometry_type"] == "Polygon"


@pytest.mark.asyncio
async def test_geojson_unclosed_ring_is_refused(auth_override, client):
    auth_override("test-user-wri")
    unclosed = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1]]]}
    content = _geojson(_feature({"name": "Open"}, unclosed))

    res = await _upload_geojson(client, content)
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == [
        "feature 1: boundary is not closed"
    ]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_an_area_over_the_limit_fails_the_upload(auth_override, client):
    auth_override("test-user-wri")
    one_degree = {
        "type": "Polygon",
        "coordinates": [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]],
    }
    content = _geojson(
        _feature({"name": "Small"}, _polygon(5, 5)),
        _feature({"name": "Big"}, one_degree),
    )

    res = await _upload_geojson(client, content)
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == [
        "feature 2: area is 1,230,878 ha; "
        "the limit is 1,000,000 ha (10,000 km²)"
    ]
    assert await _counts() == (0, 0)


@pytest.mark.asyncio
async def test_the_response_area_matches_the_search_mirror(
    auth_override, client
):
    """The upload measures area as PostGIS does for ``aois.area_km2``."""
    auth_override("test-user-wri")
    res = await _upload(client, _csv([("A", _SQUARE), ("B", _MULTI)]))
    assert res.status_code == 200, res.text

    async with async_session_maker() as session:
        mirrored = dict(
            (
                await session.execute(
                    text(
                        "SELECT name, area_km2 FROM aois "
                        "WHERE source = 'custom'"
                    )
                )
            ).all()
        )
    for area in res.json()["areas"]:
        assert area["area_km2"] == pytest.approx(
            mirrored[area["name"]], rel=1e-6
        )


@pytest.mark.asyncio
async def test_geojson_bad_features_report_each_and_create_nothing(
    auth_override, client
):
    auth_override("test-user-wri")
    content = _geojson(
        _feature({"name": "Ok"}, _polygon(0, 0)),
        _feature({}, _polygon(0, 0)),
        _feature({"name": "Point"}, {"type": "Point", "coordinates": [1, 2]}),
        _feature({"name": "No geometry"}, None),
        _feature({"name": "Projected"}, _polygon(500000, 9000000)),
    )

    res = await _upload_geojson(client, content, filename="areas.json")
    assert res.status_code == 422
    assert res.json()["detail"]["errors"] == [
        "feature 3: geometry must be a Polygon or MultiPolygon, got Point",
        "feature 4: geometry is missing",
        "feature 5: coordinates out of range; geom must be WGS84 lon/lat "
        "degrees",
    ]
    assert await _counts() == (0, 0)


def test_geojson_single_feature_accepted():
    from src.api.services.area_upload import parse_geojson

    content = json.dumps(_feature({"name": "Solo"}, _polygon(0, 0))).encode()
    [feature] = parse_geojson(content, "areas.geojson")
    assert feature.name == "Solo"
    assert _user_properties(feature.properties) == {}


@pytest.mark.parametrize(
    "content, error",
    [
        (b"\xff\xfe", "file is not valid UTF-8"),
        (b"{not json", "file is not valid JSON"),
        (b"[]", "file must be a GeoJSON FeatureCollection or Feature"),
        (
            json.dumps(_polygon(0, 0)).encode(),
            "file must be a GeoJSON FeatureCollection or Feature",
        ),
        (_geojson(), "file has no features"),
        (
            json.dumps({"type": "FeatureCollection", "features": {}}).encode(),
            "features must be a list",
        ),
        (
            _geojson(
                _feature({"name": "A"}, _polygon(0, 0)),
                crs={
                    "type": "name",
                    "properties": {"name": "urn:ogc:def:crs:EPSG::3857"},
                },
            ),
            "unsupported crs urn:ogc:def:crs:EPSG::3857",
        ),
        (
            _geojson(_feature({"name": "A", "NAME": "B"}, _polygon(0, 0))),
            "feature 1: duplicate property: name",
        ),
        (
            _geojson(_feature({"name": "A"}, {"type": "Polygon"})),
            "feature 1: invalid geometry",
        ),
        (_geojson({"type": "Point"}), "feature 1: not a GeoJSON Feature"),
        (
            _geojson(_feature([], _polygon(0, 0))),
            "feature 1: properties must be an object",
        ),
    ],
)
def test_geojson_invalid_files(content, error):
    from src.api.services.area_upload import (
        UploadValidationError,
        parse_geojson,
    )

    with pytest.raises(UploadValidationError) as excinfo:
        parse_geojson(content, "areas.geojson")
    assert excinfo.value.errors[0].startswith(error)


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_geojson_square_with_a_non_finite_corner_is_refused(literal):
    """Python's JSON reader accepts these literals. Before the finite check,
    repair dropped the corner and stored a triangle of half the area."""
    from src.api.services.area_upload import (
        UploadValidationError,
        parse_geojson,
    )

    ring = f"[[0,0],[0,0.05],[{literal},0.05],[0.05,0],[0,0]]"
    content = (
        '{"type":"Feature","properties":{},'
        f'"geometry":{{"type":"Polygon","coordinates":[{ring}]}}}}'
    ).encode()
    with pytest.raises(UploadValidationError) as excinfo:
        parse_geojson(content, "areas.geojson")
    assert excinfo.value.errors == [
        "feature 1: coordinates must be finite numbers"
    ]


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_geojson_non_finite_property_is_refused(literal):
    """Postgres jsonb rejects NaN and Infinity, so properties must too."""
    from src.api.services.area_upload import (
        UploadValidationError,
        parse_geojson,
    )

    content = (
        f'{{"type":"Feature","properties":{{"score":{literal}}},'
        '"geometry":{"type":"Polygon","coordinates":'
        "[[[0,0],[0,0.05],[0.05,0.05],[0.05,0],[0,0]]]}}"
    ).encode()
    with pytest.raises(UploadValidationError) as excinfo:
        parse_geojson(content, "areas.geojson")
    assert excinfo.value.errors == [
        "feature 1: properties must not contain NaN or Infinity"
    ]


@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
def test_shapefile_non_finite_attribute_is_coerced_to_null(bad):
    from src.api.services.area_upload import _to_jsonable

    assert _to_jsonable(bad) is None


@pytest.mark.parametrize("literal", ["NaN", "Inf"])
def test_csv_square_with_a_non_finite_corner_is_refused(literal):
    from src.api.services.area_upload import UploadValidationError, parse_csv

    wkt = f"POLYGON ((0 0, 0 0.05, {literal} 0.05, 0.05 0, 0 0))"
    with pytest.raises(UploadValidationError) as excinfo:
        parse_csv(_csv([("A", wkt)]), "areas.csv")
    assert excinfo.value.errors == [
        "row 1: coordinates must be finite numbers"
    ]


def test_geojson_wgs84_crs_member_accepted():
    from src.api.services.area_upload import parse_geojson

    content = _geojson(
        _feature({"name": "A"}, _polygon(0, 0)),
        crs={
            "type": "name",
            "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"},
        },
    )
    assert [f.name for f in parse_geojson(content, "areas.geojson")] == ["A"]


def test_geojson_feature_cap():
    from src.api.services.area_upload import (
        UploadValidationError,
        parse_geojson,
    )

    content = _geojson(
        *[
            _feature({"name": f"Area {i}"}, _polygon(0, 0))
            for i in range(MAX_FEATURES + 1)
        ]
    )
    with pytest.raises(UploadValidationError) as excinfo:
        parse_geojson(content, "areas.geojson")
    assert excinfo.value.errors == [
        f"too many features; the limit is {MAX_FEATURES}"
    ]


# --- Requirements (PZB-1624) ----------------------------------------------

_REQUIREMENTS = "/api/custom_areas/upload/requirements"


@pytest.mark.asyncio
async def test_requirements_need_no_sign_in_and_are_cached(client):
    res = await client.get(_REQUIREMENTS)
    assert res.status_code == 200, res.text
    assert res.headers["cache-control"] == "public, max-age=3600"


@pytest.mark.asyncio
async def test_requirements_are_the_limits_the_upload_enforces(client):
    body = (await client.get(_REQUIREMENTS)).json()
    assert body["max_file_bytes"] == MAX_UPLOAD_BYTES
    assert body["max_uncompressed_bytes"] == MAX_UNCOMPRESSED_BYTES
    assert body["max_areas"] == MAX_FEATURES
    assert body["max_area_km2"] == MAX_AREA_KM2
    assert body["min_area_km2"] is None
    assert body["buffer"] is None  # Until PZB-1620.
    assert [f["label"] for f in body["formats"]] == [
        "CSV",
        "Zipped shapefile",
        "GeoJSON",
    ]
    fallback = body["name_fallback"].replace("<file name>", "plots")
    assert fallback.replace("<n>", "3") == _fallback_name("plots.csv", 3)


@pytest.mark.asyncio
async def test_every_advertised_format_uploads(auth_override, client):
    """A format listed but not accepted fails here, and so does a new one
    added without a sample below."""
    import geopandas as gpd

    auth_override("test-user-wri")
    shapefile = gpd.GeoDataFrame(
        {"name": ["A"], "geometry": [_square(30, 10)]}, crs="EPSG:4326"
    )
    samples = {
        ".csv": _csv([("A", _SQUARE)]),
        ".zip": _shapefile_zip(shapefile),
        ".geojson": _geojson(_feature({"name": "A"}, _polygon(5, 5))),
        ".json": _geojson(_feature({"name": "A"}, _polygon(5, 5))),
    }
    formats = (await client.get(_REQUIREMENTS)).json()["formats"]
    for extension in (e for f in formats for e in f["extensions"]):
        res = await _upload(client, samples[extension], f"areas{extension}")
        assert res.status_code == 200, (extension, res.text)
