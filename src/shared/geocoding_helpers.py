import json
from typing import Any, Dict, Optional, Union
from uuid import UUID

from sqlalchemy import select, text

from src.api.data_models import CustomAreaOrm
from src.shared.aoi_search_sql import HIERARCHY_SCORES
from src.shared.database import (
    get_connection_from_pool,
    get_session_from_pool,
)
from src.shared.logging_config import get_logger
from src.shared.request_context import current_user_id

logger = get_logger(__name__)

# The GFW concession sources, one per concession type. Their areas are
# concession parcels: a name or a company matches many of them.
CONCESSION_SOURCES = (
    "oil_palm",
    "rspo_oil_palm",
    "logging",
    "mining",
    "wood_fiber",
)

SUBREGION_TO_SUBTYPE_MAPPING = {
    "country": "country",
    "state": "state-province",
    "district": "district-county",
    "municipality": "municipality",
    "locality": "locality",
    "neighbourhood": "neighbourhood",
    "kba": "key-biodiversity-area",
    "wdpa": "protected-area",
    "landmark": "indigenous-and-community-land",
    "oil_palm": "oil-palm-concession",
    "logging": "logging-concession",
    "mining": "mining-concession",
    "rspo_oil_palm": "rspo-oil-palm-concession",
    "wood_fiber": "wood-fiber-concession",
    "custom": "custom-area",
}

CONCESSION_SUBTYPES = frozenset(
    SUBREGION_TO_SUBTYPE_MAPPING[source] for source in CONCESSION_SOURCES
)


# The id column that each source used before the AOI tables were unified.
# `aois.source_id` now holds every id as text, so no read path resolves an AOI
# through these names. Three places still need them:
#   * `GET /api/metadata` returns them as `layer_id_mapping`. The frontend uses
#     it to address tile layers, so this is a public contract.
#   * Subregion expansion and the global-country query return the id under its
#     source-specific name, for the same mapping.
#   * The ingest scripts use the name to name their indexes.
AOI_SOURCE_ID_COLUMNS = {
    "kba": "sitrecid",
    "landmark": "landmark_id",
    "oil_palm": "gfw_fid",
    "logging": "gfw_fid",
    "mining": "gfw_fid",
    "rspo_oil_palm": "gfw_fid",
    "wood_fiber": "gfw_fid",
    "wdpa": "wdpa_pid",
    "gadm": "gadm_id",
    "custom": "id",
}


# The table that holds each source's raw rows. `build-aois` transforms them into
# `aois`. Only that command reads these tables. No API or agent path reads them.
# Their future is not decided (see docs/aoi-architecture).
SOURCE_STAGING_TABLES = {
    "kba": "geometries_kba",
    "landmark": "geometries_landmark",
    "oil_palm": "geometries_oil_palm",
    "logging": "geometries_logging",
    "mining": "geometries_mining",
    "rspo_oil_palm": "geometries_rspo_oil_palm",
    "wood_fiber": "geometries_wood_fiber",
    "wdpa": "geometries_wdpa",
    "gadm": "geometries_gadm",
    "custom": "custom_areas",
}


# GADM LEVELS. `col_name` is the level's id column in GADM's own files,
# `name_col` the column holding that level's name. Level 0 is the exception
# GADM calls COUNTRY rather than NAME_0, which is why `name_col` is declared
# per level instead of derived from `col_name` by the callers that need it.
GADM_LEVELS = {
    "country": {"col_name": "GID_0", "name_col": "COUNTRY", "name": "iso"},
    "state-province": {
        "col_name": "GID_1",
        "name_col": "NAME_1",
        "name": "adm1",
    },
    "district-county": {
        "col_name": "GID_2",
        "name_col": "NAME_2",
        "name": "adm2",
    },
    "municipality": {
        "col_name": "GID_3",
        "name_col": "NAME_3",
        "name": "adm3",
    },
    "locality": {"col_name": "GID_4", "name_col": "NAME_4", "name": "adm4"},
    "neighbourhood": {
        "col_name": "GID_5",
        "name_col": "NAME_5",
        "name": "adm5",
    },
}

GADM_SUBTYPE_MAP = {val["col_name"]: key for key, val in GADM_LEVELS.items()}

# Matches standard GADM IDs (3-letter ISO prefix): "USA", "BRA.16_1", "IND.12.26_1", etc.
# Excludes disputed-territory codes like "Z01", "Z02" which downstream APIs reject.
GADM_STANDARD_ID_RE = r"^[A-Z]{3}"


# Friendly source aliases accepted from callers (e.g. the search API) and
# mapped onto the canonical source keys.
SOURCE_ALIASES = {
    "protectedareas": "wdpa",
    "protected_areas": "wdpa",
    "protected-areas": "wdpa",
}

VALID_AOI_SOURCES = set(AOI_SOURCE_ID_COLUMNS.keys())


def normalize_aoi_source(source: str) -> str:
    """Map a (possibly aliased) source name onto a canonical source key."""
    key = SOURCE_ALIASES.get(source.lower(), source.lower())
    if key not in VALID_AOI_SOURCES:
        raise ValueError(
            f"Invalid source: {source}. Must be one of: "
            f"{', '.join(sorted(VALID_AOI_SOURCES))}"
        )
    return key


# The default bbox when an AOI has no bbox, or no row. AOIIndex and
# aoi_selection use the same default.
WORLD_BBOX = [-180.0, -90.0, 180.0, 90.0]


# A subtype missing from the hierarchy prior would rank as 0 in SQL and raise
# in the scorer, so pin the coverage at import time. The table itself lives
# with the shared SQL, because the token rebuild stores it.
assert set(HIERARCHY_SCORES) == set(SUBREGION_TO_SUBTYPE_MAPPING.values())


async def fetch_aoi_bbox_or_none(
    source: str, src_id: str
) -> Optional[list[float]]:
    """Return the bbox of one AOI, found by ``(source, src_id)``, or None.

    The bbox is computed at build time, so this function reads it and does
    not derive it. It returns None if the AOI or its bbox is missing, and it
    logs that result. Use it when the world bbox would be a wrong value, for
    example to measure the area that imagery covers.
    """
    if source not in VALID_AOI_SOURCES:
        # This function does not accept the source aliases that `search_aois`
        # accepts, so a caller that sends `protectedareas` reaches this line.
        reason = "invalid_source"
    else:
        query = text(
            "SELECT bbox FROM aois "
            "WHERE source = :source AND source_id = ANY(:src_ids) "
            "AND NOT is_deprecated"
        )
        async with get_connection_from_pool() as conn:
            result = await conn.execute(
                query,
                {
                    "source": source,
                    "src_ids": stored_source_ids(source, src_id),
                },
            )
            row = result.fetchone()
            if row and row[0]:
                return row[0]

        # A missing row and a null bbox need different repairs, so the log
        # names the cause. A missing row shows a stale id, or a build that
        # skipped the AOI. A null bbox shows a build that wrote the row
        # without a bbox.
        reason = "null_bbox" if row else "no_row"

    logger.warning(
        "AOI bbox lookup found no bbox.",
        source=source,
        src_id=src_id,
        reason=reason,
    )
    return None


async def fetch_aoi_bbox(source: str, src_id: str) -> list[float]:
    """Return the bbox of one AOI, or the world bbox if it is missing.

    The map then shows the whole world, and the user sees no sign of the
    cause. ``fetch_aoi_bbox_or_none`` logs the cause.
    """
    return await fetch_aoi_bbox_or_none(source, src_id) or WORLD_BBOX


async def fetch_aoi_names(
    pairs: list[tuple[str, str]],
) -> dict[tuple[str, str], str]:
    """Return the names of the AOIs found by ``(source, src_id)``, in one
    query.

    A pair with no live row is left out, and the caller chooses the
    fallback. Custom areas are mirrored into ``aois`` with the source
    ``custom``, so they are found too. The lookup is not scoped to a user,
    so call it only for areas the user's request already reached, such as
    an analysis that succeeded.
    """
    if not pairs:
        return {}
    query = text(
        "SELECT source, source_id, name FROM aois "
        "WHERE source = ANY(:sources) AND source_id = ANY(:src_ids) "
        "AND NOT is_deprecated"
    )
    asked_by_stored = {}
    for source, src_id in pairs:
        for stored_id in stored_source_ids(source, src_id):
            asked_by_stored[(source, stored_id)] = (source, src_id)
    async with get_connection_from_pool() as conn:
        result = await conn.execute(
            query,
            {
                "sources": sorted({source for source, _ in asked_by_stored}),
                "src_ids": sorted({src_id for _, src_id in asked_by_stored}),
            },
        )
        rows = result.fetchall()
    # ANY on each column also matches pairs that cross, such as one
    # pair's source with another's id, so keep the pairs asked for.
    names = {}
    for source, src_id, name in rows:
        if (source, src_id) in asked_by_stored:
            names[asked_by_stored[(source, src_id)]] = name
    return names


def format_id(idx):
    """Remove the GADM version suffix from an id, and return a string.

    A GADM id carries a version suffix, such as the ``_1`` in ``BRA.16_1``.
    The suffix is not part of the hierarchy, and the external analytics API
    rejects it. This function removes ``_1`` through ``_5``.
    """
    idx = str(idx)
    if idx[-2:] in ["_1", "_2", "_3", "_4", "_5"]:
        return idx[:-2]
    return idx


def stored_source_ids(source: str, src_id: str) -> list[str]:
    """The ids the AOI tables may hold an AOI under. They keep GADM's version
    suffix ("BRA.14_1"), which ids from the analytics API ("BRA.14") lack."""
    if source != "gadm":
        return [src_id]
    base = format_id(src_id)
    return [base, *(f"{base}_{version}" for version in range(1, 6))]


def _response_src_id(source: str, src_id: str) -> Union[int, str]:
    """Keep the ``src_id`` type that geometry responses used before unification.

    ``geometries_kba.sitrecid`` was numeric, so a KBA lookup returned an int.
    ``GeometryResponse.src_id`` is ``int | str`` for that reason. ``aois`` stores
    every id as text, so this cast keeps the response type for KBA clients.
    """
    if source == "kba":
        try:
            return int(src_id)
        except ValueError:
            pass
    return src_id


async def get_geometry_data(
    source: str, src_id: str, user_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Get geometry data by source and source ID.

    A reference source reads the unified ``aois`` table and returns the
    normalized MultiPolygon. ``custom`` reads ``custom_areas`` and returns the
    drawn parts unchanged, so one part gives a ``Polygon`` and two or more
    give a ``GeometryCollection``. The mirrored ``aois`` geometry for a custom
    area is dissolved, so reading it here would change the shape that the
    analytics, thumbnail and mosaic callers already get.

    The reference query does not filter ``is_disputed``. This function finds
    an AOI by id, so it must still return a disputed area. It also does not
    normalize source aliases, so ``protectedareas`` raises.

    This function opens its own session; the caller passes none.

    Args:
        source: Source type (gadm, kba, landmark, wdpa, custom)
        src_id: Source-specific ID
        user_id: User ID (required for custom areas; falls back to request context)

    Returns:
        Dict with name, subtype, source, src_id, and geometry, or None if not
        found. ``geometry`` is None when a custom area holds no parsable part.
        ``subtype`` is ``custom`` for a custom area, and not the
        ``custom-area`` value that the mirror writes.

    Raises:
        ValueError: For invalid source or missing user_id for custom areas
    """

    async with get_session_from_pool() as session:
        if source == "custom":
            user_id = user_id or current_user_id()
            if not user_id:
                raise ValueError("user_id required for custom areas")

            try:
                area_id = UUID(src_id)
            except ValueError:
                raise ValueError(
                    f"Invalid UUID format for custom area ID: {src_id}"
                )

            stmt = select(CustomAreaOrm).filter_by(id=area_id, user_id=user_id)
            result = await session.execute(stmt)
            custom_area = result.scalars().first()

            if not custom_area:
                return None

            # Parse the stored geometries JSONB field
            try:
                geometries = (
                    [
                        json.loads(geom_str)
                        for geom_str in custom_area.geometries
                    ]
                    if custom_area.geometries
                    else []
                )

                if len(geometries) == 0:
                    geometry = None
                elif len(geometries) == 1:
                    geometry = geometries[0]
                else:
                    # Multiple geometries - return as GeometryCollection
                    geometry = {
                        "type": "GeometryCollection",
                        "geometries": geometries,
                    }
            except (json.JSONDecodeError, IndexError):
                geometry = None

            return {
                "name": custom_area.name,
                "subtype": "custom",
                "source": source,
                "src_id": src_id,
                "geometry": geometry,
            }

        # Handle standard geometry sources
        if source not in VALID_AOI_SOURCES:
            raise ValueError(
                f"Invalid source: {source}. Must be one of: "
                f"{', '.join(sorted(VALID_AOI_SOURCES))}"
            )

        # One query serves every reference source, because source_id is text for
        # all of them. The query does not filter is_disputed. Search excludes
        # disputed rows, but this lookup finds an AOI by id and must still
        # return them.
        sql_query = """
            SELECT name, subtype, ST_AsGeoJSON(geometry) AS geometry_json
            FROM aois
            WHERE source = :source
              AND source_id = ANY(:src_ids)
              AND NOT is_deprecated
        """

        q = await session.execute(
            text(sql_query),
            {"source": source, "src_ids": stored_source_ids(source, src_id)},
        )
        result = q.first()

        if not result:
            return None

        # Parse GeoJSON string
        try:
            geometry = (
                json.loads(result.geometry_json)
                if result.geometry_json
                else None
            )
        except json.JSONDecodeError:
            geometry = None

        return {
            "name": result.name,
            "subtype": result.subtype,
            "source": source,
            "src_id": _response_src_id(source, src_id),
            "geometry": geometry,
        }
