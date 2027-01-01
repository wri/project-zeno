"""AOIs found through the analytics API, in the shape the AOI tables give:
one row per AOI with ``source``, ``src_id``, ``name``, ``subtype`` and
``bbox``. The API's GADM ids have no version suffix ("BRA.14", not
"BRA.14_1"), and a suffixed id sent to it loses its suffix first."""

from typing import Optional

import httpx
import pandas as pd

from src.shared.geocoding_helpers import (
    AOI_SOURCE_ID_COLUMNS,
    SUBREGION_TO_SUBTYPE_MAPPING,
    WORLD_BBOX,
    format_id,
)

SOURCE_BY_AOI_TYPE = {
    "admin": "gadm",
    "key_biodiversity_area": "kba",
    "protected_area": "wdpa",
    "indigenous_land": "landmark",
    "custom_aoi": "custom",
}
AOI_TYPE_BY_SOURCE = {
    source: aoi_type for aoi_type, source in SOURCE_BY_AOI_TYPE.items()
}

# Admin levels below a country, by the subregion names the geocoder uses.
ADMIN_LEVELS = {
    "country": 0,
    "state": 1,
    "district": 2,
    "municipality": 3,
    "locality": 4,
    "neighbourhood": 5,
}
ADMIN_SUBTYPES = [
    SUBREGION_TO_SUBTYPE_MAPPING[subregion] for subregion in ADMIN_LEVELS
]

# The most subregions one request may list.
PAGE_LIMIT = 1000


class AnalyticsAois:
    def __init__(
        self,
        base_url: str,
        headers: dict[str, str],
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout_seconds: float = 60,
    ):
        self.base_url = base_url.rstrip("/")
        self.headers = headers
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    async def search(
        self,
        name: str,
        source: Optional[str] = None,
        user_id: Optional[str] = None,
        limit: int = 10,
    ) -> pd.DataFrame:
        """The AOIs whose names best match, best first. ``name`` is the
        stored, comma-joined name; ``leaf`` the AOI's own."""
        params: dict[str, str] = {"q": name}
        if source is not None:
            params["type"] = AOI_TYPE_BY_SOURCE[source]
        if user_id:
            params["user_id"] = user_id
        params["limit"] = str(limit)
        matches = await self.get("/v0/aois/search", params)
        rows = []
        for match in matches["data"]:
            if match["aoi_type"] in SOURCE_BY_AOI_TYPE:
                rows.append(
                    {
                        **aoi_row(match),
                        "name": match["display_name"],
                        "leaf": match["name"],
                    }
                )
        found = pd.DataFrame(rows)
        if not found.empty:
            found["similarity_score"] = 1 - found.index / len(found)
        return found

    async def subregions(
        self, subregion: str, source: str, src_id: str, row_limit: int
    ) -> pd.DataFrame:
        """Up to ``row_limit`` of the AOIs a subregion name means within an
        AOI. Empty when the API can't list them."""
        if subregion in ADMIN_LEVELS:
            params = {"subregion_type": f"admin_{ADMIN_LEVELS[subregion]}"}
        else:
            params = {"subregion_type": AOI_TYPE_BY_SOURCE[subregion]}
        parent = f"/v0/aois/{AOI_TYPE_BY_SOURCE[source]}/{format_id(src_id)}"
        return await self.listed(f"{parent}/subregions", params, row_limit)

    async def countries(self) -> pd.DataFrame:
        """Every country, each with the world's bounding box: a global
        comparison doesn't zoom to one country."""
        params = {"subregion_type": "admin"}
        found = await self.listed(
            "/v0/aois/global/global/subregions", params, row_limit=PAGE_LIMIT
        )
        found["bbox"] = [WORLD_BBOX] * len(found)
        return found

    async def listed(
        self, path: str, params: dict, row_limit: int
    ) -> pd.DataFrame:
        rows: list[dict] = []
        offset: Optional[int] = 0
        while offset is not None and len(rows) < row_limit:
            page_params = {
                **params,
                "limit": str(min(row_limit - len(rows), PAGE_LIMIT)),
                "offset": str(offset),
            }
            try:
                page = await self.get(path, page_params)
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 422:
                    raise
                break
            for area in page["data"]:
                rows.append(subregion_row(area))
            offset = page["next_offset"]
        return pd.DataFrame(rows)

    async def get(self, path: str, params: dict) -> dict:
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self.transport
        ) as client:
            response = await client.get(
                self.base_url + path, params=params, headers=self.headers
            )
        response.raise_for_status()
        return response.json()


def aoi_row(area: dict) -> dict:
    source = SOURCE_BY_AOI_TYPE[area["aoi_type"]]
    if source == "gadm":
        subtype = ADMIN_SUBTYPES[area["aoi_id"].count(".")]
    else:
        subtype = SUBREGION_TO_SUBTYPE_MAPPING[source]
    return {
        "source": source,
        "src_id": area["aoi_id"],
        "subtype": subtype,
        "bbox": area.get("bbox") or WORLD_BBOX,
    }


def subregion_row(area: dict) -> dict:
    """A subregion, with its id also under its source's id column, which the
    frontend reads."""
    row = aoi_row(area)
    return {
        "name": area["name"],
        "subtype": row["subtype"],
        AOI_SOURCE_ID_COLUMNS[row["source"]]: row["src_id"],
        "source": row["source"],
        "src_id": row["src_id"],
        "bbox": row["bbox"],
    }
