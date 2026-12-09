"""Sentinel-2 imagery provider: the request, rendered in the browser.

The provider does no I/O. AOIs whose bboxes together spread over more than
MAX_AREA_KM2 get an error: imagery of so large an area is too slow to
search and draw. Otherwise it resolves the request (target date, search
window, cloud limit) into a recipe and writes its token as ``mosaic_id``.
The frontend decodes the token, searches earth-search and draws the scenes
itself (project-zeno-next ``src/features/imagery``). The scene search result
exists only in the browser; it reports it in ``view_context.visible_imagery``.
"""

import math
from datetime import date, timedelta
from typing import Any, Optional

from src.agent.i18n import t
from src.agent.imagery.base import ImageryProviderResult, ImageryRequest
from src.agent.models import ImageryState
from src.shared.imagery_recipe import (
    MAX_AREA_KM2,
    ImageryRecipe,
    encode_recipe,
)

DEFAULT_WINDOW_DAYS = 7
# Loose on purpose: the map ranks scenes least cloudy first, so a high limit
# only adds fallback scenes where nothing clearer covers the area.
DEFAULT_MAX_CLOUD_COVER = 50


def resolve_recipe(request: ImageryRequest) -> ImageryRecipe:
    """The request with the backend defaults and limits applied.

    No date means about the past two weeks: target a week ago, ±7 days.
    """
    # src_id as a string: some sources have numeric ids, and the frontend
    # reads (and rebuilds) the token with string ids.
    aoi_refs = tuple(
        (aoi["source"], str(aoi["src_id"])) for aoi in request.aois
    )
    return ImageryRecipe(
        aois=aoi_refs,
        target_date=request.target_date
        or (date.today() - timedelta(days=DEFAULT_WINDOW_DAYS)),
        window_days=max(1, min(request.window_days, 183))
        if request.window_days is not None
        else DEFAULT_WINDOW_DAYS,
        max_cloud_cover=max(1, min(request.max_cloud_cover, 100))
        if request.max_cloud_cover is not None
        else DEFAULT_MAX_CLOUD_COVER,
    )


# Authalic radius of WGS84: a sphere of the ellipsoid's surface area. A box
# on it is within 1 % of the same box on the ellipsoid.
_AUTHALIC_RADIUS_KM = 6371.0072


Box = tuple[float, float, float, float]


def _parse_bbox(bbox: Any) -> Optional[Box]:
    """[west, south, east, north] in degrees, or None for a bad value."""
    try:
        west, south, east, north = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return None
    if not -90 <= south <= north <= 90:
        return None
    if not (-180 <= west <= 180 and -180 <= east <= 180):
        return None
    return west, south, east, north


def _lon_span(west: float, east: float) -> tuple[float, float]:
    """A bbox's longitudes as (start, width) on the circle.

    west > east crosses the antimeridian. west == east is every longitude:
    the antimeridian-aware bbox of Antarctica is [0, -90, 0, -59.6].
    """
    if west == east:
        return -180.0, 360.0
    # [-180, ..., 180, ...] is 360° wide: not a modulo, which gives 0.
    return west, east - west if east > west else east - west + 360


def _combined_width(spans: list[tuple[float, float]]) -> float:
    """Degrees of longitude of the smallest arc that holds every span: 360
    less the largest gap between them."""
    if any(width >= 360 for _, width in spans):
        return 360.0
    ordered = sorted(spans)
    merged: list[list[float]] = []
    for start, width in ordered:
        end = start + width
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    gaps = [b[0] - a[1] for a, b in zip(merged, merged[1:])]
    gaps.append(merged[0][0] + 360 - merged[-1][1])
    return 360 - max(0.0, max(gaps))


def aoi_spread_km2(aois: list[dict]) -> Optional[float]:
    """The area in km² of the one bbox that holds the bboxes of all AOIs.

    This is the area the imagery covers, not the area of the shapes: a
    river or a group of islands spreads over far more than its own area.
    None when an AOI has no usable bbox; the browser checks again.
    """
    parsed = [_parse_bbox(aoi.get("bbox")) for aoi in aois]
    boxes: list[Box] = [box for box in parsed if box is not None]
    if not boxes or len(boxes) < len(parsed):
        return None
    width = _combined_width([_lon_span(box[0], box[2]) for box in boxes])
    south = min(box[1] for box in boxes)
    north = max(box[3] for box in boxes)
    return (
        _AUTHALIC_RADIUS_KM**2
        * math.radians(width)
        * (math.sin(math.radians(north)) - math.sin(math.radians(south)))
    )


class Sentinel2ImageryProvider:
    """Resolve a Sentinel-2 request into the imagery state the map renders."""

    async def get_imagery(
        self, request: ImageryRequest
    ) -> ImageryProviderResult:
        aoi_names = [aoi["name"] for aoi in request.aois]
        # Refuse AOIs that spread over too large an area, so the agent does
        # not report imagery that never shows.
        area = aoi_spread_km2(request.aois)
        if area is not None and area > MAX_AREA_KM2:
            return ImageryProviderResult(
                status="error",
                message=await t(
                    "show_imagery.aoi_too_large",
                    request.language,
                    aois=", ".join(aoi_names),
                    area_km2=f"{area:,.0f}",
                    limit_km2=f"{MAX_AREA_KM2:,}",
                ),
            )

        recipe = resolve_recipe(request)
        imagery = ImageryState(
            provider="sentinel-2",
            mosaic_id=encode_recipe(recipe),
            target_date=recipe.target_date.isoformat(),
            window_days=recipe.window_days,
            max_cloud_cover=recipe.max_cloud_cover,
            aoi_names=aoi_names,
        )
        message = await t(
            "show_imagery.success_client",
            request.language,
            aois=", ".join(aoi_names),
            target_date=recipe.target_date.isoformat(),
            window_days=recipe.window_days,
            cloud_cover=recipe.max_cloud_cover,
        )
        return ImageryProviderResult(
            status="success", imagery=imagery, message=message
        )
