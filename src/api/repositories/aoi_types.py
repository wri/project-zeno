"""The analytics API's AOI type for each AOI source stored in Postgres."""

from src.api.services.subscription import AoiType
from src.shared.geocoding_helpers import (
    CONCESSION_SOURCES,
    normalize_aoi_source,
)

AOI_TYPES_BY_SOURCE = {
    "gadm": AoiType.ADMIN,
    "wdpa": AoiType.PROTECTED_AREA,
    "kba": AoiType.KEY_BIODIVERSITY_AREA,
    "landmark": AoiType.INDIGENOUS_LAND,
    "custom": AoiType.CUSTOM,
    **{source: AoiType.CONCESSION for source in CONCESSION_SOURCES},
}


def aoi_type_for_source(source: str) -> AoiType:
    """Map a stored AOI source, in any case or alias, to the analytics API's
    AOI type."""
    return AOI_TYPES_BY_SOURCE[normalize_aoi_source(source)]
