"""Sentinel-2 imagery is a request for the browser: no I/O on the server.
AOIs that spread over too large an area get an error instead."""

from datetime import date, timedelta

import pytest

from src.agent.imagery import ImageryRequest, Sentinel2ImageryProvider
from src.agent.imagery.sentinel2 import aoi_spread_km2
from src.shared.imagery_recipe import decode_recipe

AOI = {"source": "gadm", "src_id": "BRA.22.25_2", "name": "Jaru"}
# Real stored bboxes: [west, south, east, north].
JARU_BBOX = [-62.9, -10.6, -62.0, -9.9]
MATO_GROSSO_BBOX = [-61.63, -18.04, -50.22, -7.35]


def aoi(name, bbox):
    return {"source": "gadm", "src_id": name, "name": name, "bbox": bbox}


@pytest.mark.parametrize(
    "bbox", [MATO_GROSSO_BBOX, [-180.0, -90.0, 180.0, 90.0]]
)
async def test_refuses_an_aoi_that_spreads_over_the_limit(bbox):
    # The second bbox is pick_aoi's default and that of every country in a
    # global query: 360° wide, not 0°.
    result = await Sentinel2ImageryProvider().get_imagery(
        request(aois=[aoi("Mato Grosso", bbox)])
    )
    assert result.status == "error"
    assert result.imagery is None


async def test_refusal_message_groups_digits_without_a_comma():
    result = await Sentinel2ImageryProvider().get_imagery(
        request(aois=[aoi("Mato Grosso", MATO_GROSSO_BBOX)])
    )
    assert result.message.startswith(
        "Mato Grosso spreads over an area of about 1\u202f4"
    )
    assert "50\u202f000 km² or less" in result.message


async def test_refusal_lists_at_most_five_names():
    # A global query: every country has the world bbox.
    countries = [aoi(f"C{i}", [-180.0, -90.0, 180.0, 90.0]) for i in range(7)]
    result = await Sentinel2ImageryProvider().get_imagery(
        request(aois=countries)
    )
    assert result.message.startswith(
        "C0, C1, C2, C3, C4 and 2 more spreads over"
    )


async def test_shows_an_aoi_with_a_small_spread():
    result = await Sentinel2ImageryProvider().get_imagery(
        request(aois=[aoi("Jaru", JARU_BBOX)])
    )
    assert result.status == "success"


async def test_shows_imagery_without_a_bbox():
    # No bbox to measure: the browser checks again before it searches.
    result = await Sentinel2ImageryProvider().get_imagery(request())
    assert result.status == "success"


def test_spread_of_a_degree_square_at_the_equator():
    # On the authalic sphere; the WGS84 ellipsoid gives 12,308.5 km².
    assert aoi_spread_km2([aoi("a", [0, 0, 1, 1])]) == pytest.approx(
        12_308.5, rel=0.01
    )


def test_spread_shrinks_toward_the_poles():
    ratio = aoi_spread_km2([aoi("a", [0, 60, 1, 61])]) / aoi_spread_km2(
        [aoi("a", [0, 0, 1, 1])]
    )
    assert ratio == pytest.approx(0.5, abs=0.01)


def test_spread_of_every_longitude():
    # Antarctica's stored bbox writes every longitude as west == east.
    antarctica = aoi(
        "Antarctica", [0, -89.99999999999989, 0, -59.59374999999994]
    )
    world_band = aoi(
        "band", [-180, -89.99999999999989, 180, -59.59374999999994]
    )
    assert aoi_spread_km2([antarctica]) == pytest.approx(
        aoi_spread_km2([world_band])
    )
    assert aoi_spread_km2([antarctica]) > 10_000_000


ONE = [0, 0, 1, 1]


@pytest.mark.parametrize(
    ("bboxes", "same_as"),
    [
        # Fiji's box runs from 177°E to 178°W: 5° wide, not 355°.
        ([[177, -19, -178, -16]], [0, -19, 5, -16]),
        # Two 1° squares 10° apart spread over a 10° × 1° box.
        ([ONE, [9, 0, 10, 1]], [0, 0, 10, 1]),
        # Overlapping boxes count once.
        ([ONE, ONE], ONE),
        # 179°E and 179°W are 2° apart across the antimeridian, not 358°.
        ([[179, 0, 179.5, 1], [-179.5, 0, -179, 1]], [0, 0, 2, 1]),
        # An island inside the wrapped part of a box adds nothing.
        (
            [[177, -19, -178, -16], [-179.9, -17, -179.8, -16.8]],
            [0, -19, 5, -16],
        ),
        # A box inside another's longitudes adds nothing.
        ([[0, 0, 10, 1], [2, 0, 3, 1]], [0, 0, 10, 1]),
    ],
)
def test_spread_is_the_box_that_holds_the_bboxes(bboxes, same_as):
    spread = aoi_spread_km2([aoi(str(i), b) for i, b in enumerate(bboxes)])
    assert spread == pytest.approx(aoi_spread_km2([aoi("box", same_as)]))


def test_spread_is_unknown_without_a_bbox_on_every_aoi():
    # Analysis templates send AOIs with no bbox key at all.
    no_bbox = {"source": "gadm", "src_id": "b", "name": "b"}
    assert aoi_spread_km2([aoi("a", ONE), no_bbox]) is None


def request(**overrides) -> ImageryRequest:
    values = {
        "aois": [AOI],
        "target_date": date(2026, 11, 10),
        "language": "en",
    }
    values.update(overrides)
    return ImageryRequest(**values)


async def test_writes_a_client_recipe_and_no_tile_url():
    result = await Sentinel2ImageryProvider().get_imagery(
        request(window_days=30, max_cloud_cover=50)
    )
    assert result.status == "success"
    imagery = result.imagery
    assert imagery.tile_url is None
    assert imagery.aoi_names == ["Jaru"]
    assert (imagery.target_date, imagery.window_days) == ("2026-11-10", 30)
    assert imagery.max_cloud_cover == 50
    recipe = decode_recipe(imagery.mosaic_id)
    assert recipe.aois == (("gadm", "BRA.22.25_2"),)
    assert recipe.target_date == date(2026, 11, 10)
    assert (recipe.window_days, recipe.max_cloud_cover) == (30, 50)


async def test_message_states_the_request_not_a_scene_count():
    result = await Sentinel2ImageryProvider().get_imagery(request())
    assert result.message == (
        "Sentinel-2 imagery for Jaru around 2026-11-10 (±7 days, under 50% "
        "cloud cover) is shown on the map."
    )


async def test_defaults_to_the_past_two_weeks():
    imagery = (
        await Sentinel2ImageryProvider().get_imagery(request(target_date=None))
    ).imagery
    assert (
        imagery.target_date == (date.today() - timedelta(days=7)).isoformat()
    )
    assert (imagery.window_days, imagery.max_cloud_cover) == (7, 50)


async def test_clamps_the_search_parameters():
    imagery = (
        await Sentinel2ImageryProvider().get_imagery(
            request(window_days=400, max_cloud_cover=0)
        )
    ).imagery
    assert (imagery.window_days, imagery.max_cloud_cover) == (183, 1)


async def test_custom_areas_carry_no_owner():
    custom = {"source": "custom", "src_id": "area-1", "name": "My area"}
    imagery = (
        await Sentinel2ImageryProvider().get_imagery(request(aois=[custom]))
    ).imagery
    assert decode_recipe(imagery.mosaic_id).aois == (("custom", "area-1"),)
    assert '"u"' not in str(imagery.mosaic_id)


async def test_numeric_src_ids_are_written_as_strings():
    numeric = {"source": "wdpa", "src_id": 555555, "name": "Paracas"}
    imagery = (
        await Sentinel2ImageryProvider().get_imagery(request(aois=[numeric]))
    ).imagery
    assert decode_recipe(imagery.mosaic_id).aois == (("wdpa", "555555"),)
