import asyncio
import os
from time import monotonic
from typing import Any, Dict, Optional

import httpx

from src.agent.datasets.config import DATASETS
from src.agent.datasets.handlers.base import (
    DataPullResult,
    DataSourceHandler,
)
from src.shared.geocoding_helpers import (
    CONCESSION_SUBTYPES,
    format_id,
    get_geometry_data,
)
from src.shared.logging_config import get_logger

logger = get_logger(__name__)


# How long to wait for a pending analytics job. Jobs can legitimately run for
# minutes (the API's own timeouts are 300-600s) and this blocks a chat turn.
POLL_TIMEOUT_SECONDS = 180

# The analytics API fails a job for an area that holds no pixel centre with
# this message (data-infra FeatureTooSmallError). The same area always fails
# the same way, and the API hands back the failed job on a retry.
PERMANENT_FAILURE_MARKERS = ("AOI is too small",)


def _is_permanent_failure(message: str | None) -> bool:
    if not message:
        return False
    return any(marker in message for marker in PERMANENT_FAILURE_MARKERS)


# Wait between polls when the API sends no (usable) Retry-After.
POLL_DEFAULT_INTERVAL_SECONDS = 1.0
# How long one request (the analysis POST, the result download) may wait
# for an answer. httpx's 5 s default is too short: the API checks saved
# custom areas before it answers, which took up to 6.1 s (2026-11-20).
ANALYTICS_REQUEST_TIMEOUT_SECONDS = 30.0

ADMIN_SUBTYPES = (
    "country",
    "state-province",
    "district-county",
    "municipality",
    "locality",
    "neighbourhood",
)
# The GADM admin levels, 0 to 2, that every analytics endpoint takes and has
# precomputed results for. The API computes levels 3 to 5 on the fly.
ANALYTICS_ADMIN_SUBTYPES = ADMIN_SUBTYPES[:3]
# The AOI subtypes the analytics API knows by name, and its type for each.
NAMED_AOI_TYPES = {
    "key-biodiversity-area": "key_biodiversity_area",
    "indigenous-and-community-land": "indigenous_land",
    "protected-area": "protected_area",
}
SLUC_GADM_LEVELS = ["country", "state-province", "district-county"]

SLUC_CROPS = [
    "Banana",
    "Barley",
    "Bean",
    "Cassava",
    "Chickpea",
    "Coconut",
    "Cocoa",
    "Arabica Coffee",
    "Robusta Coffee",
    "Cotton",
    "Cowpea",
    "Groundnut",
    "Lentil",
    "Maize",
    "Pearl Millet",
    "Small Millet",
    "Oil Palm",
    "Pigeon Pea",
    "Plantain",
    "Potato",
    "Rapeseed",
    "Rice",
    "Sesame Seed",
    "Sorghum",
    "Soybean",
    "Sugarbeet",
    "Sugarcane",
    "Sunflower",
    "Sweet Potato",
    "Tea",
    "Tobacco",
    "Wheat",
    "Yams",
    "Other Cereals",
    "Other Fibre Crops",
    "Other Oil Crops",
    "Other Pulses",
    "Other Roots",
    "Rest of Crops",
    "Temperate Fruit",
    "Tropical Fruit",
    "Vegetables",
]

SLUC_GAS_TYPES = ["CO2e", "CO2", "CH4", "N2O"]

# Add dataset-specific parameters
INTEGRATED_ALERTS_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Integrated alerts"
][0]
NATURAL_LANDS_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "SBTN Natural Lands Map"
][0]
LAND_COVER_CHANGE_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Global land cover"
][0]
GRASSLANDS_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Global natural/semi-natural grassland extent"
][0]
TREE_COVER_LOSS_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Tree cover loss"
][0]
TREE_COVER_GAIN_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Tree cover gain"
][0]
FOREST_CARBON_FLUX_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Forest greenhouse gas net flux"
][0]
TREE_COVER_ID = [
    ds["dataset_id"] for ds in DATASETS if ds["dataset_name"] == "Tree cover"
][0]
TREE_COVER_LOSS_BY_DRIVER_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Tree cover loss by dominant driver"
][0]
SLUC_EMISSION_FACTORS_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"]
    == "Deforestation (sLUC) Emission Factors by Agricultural Crop"
][0]
TREE_COVER_LOSS_BY_FIRES_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Tree cover loss due to fires"
][0]
LAND_GHG_INVENTORY_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "Land GHG Monitoring System (LGMS)"
][0]
VIIRS_FIRE_ALERTS_ID = [
    ds["dataset_id"]
    for ds in DATASETS
    if ds["dataset_name"] == "VIIRS fire alerts"
][0]
# The endpoint counts high confidence detections only unless asked for more,
# so every pull asks for every level.
VIIRS_FIRE_ALERTS_CONFIDENCES = ["low", "nominal", "high"]

# The land classes the integrated alerts endpoint can restrict alerts to,
# sent as its land_filter when the dataset's context layer names one.
# natural_lands is a catalog context layer; natural_forests (the SBTN natural
# forest classes) is asked for by the alerts list only.
INTEGRATED_ALERTS_LAND_FILTERS = ("natural_lands", "natural_forests")

# AOI subtypes that the handler sends as their geometry (a feature collection).
GEOMETRY_SUBTYPES = ("custom-area", *CONCESSION_SUBTYPES)
# Every AOI subtype the analytics API takes: admin levels 0 to 5, the named
# area types and the geometries. Some datasets support fewer (see below).
ANALYTICS_AOI_SUBTYPES = (
    *ADMIN_SUBTYPES,
    *NAMED_AOI_TYPES,
    *GEOMETRY_SUBTYPES,
)
# The analytics API has no feature_collection AOI type for these endpoints.
GEOMETRY_UNSUPPORTED_IDS = {
    TREE_COVER_GAIN_ID,
    TREE_COVER_ID,
    LAND_GHG_INVENTORY_ID,
}
# Datasets the analytics API serves for saved custom areas by id, so their
# geometry needn't be sent.
SAVED_CUSTOM_AOI_DATASET_IDS = {INTEGRATED_ALERTS_ID}
# The API accepts a feature collection with this context layer, but the
# analysis then fails.
GEOMETRY_UNSUPPORTED_CONTEXT_LAYERS = {"intact_forest"}

# Canopy cover threshold used when none is selected, for both the map and
# analytics.
DEFAULT_CANOPY_COVER = 30

# Default canopy cover threshold for natural forest loss. A user-selected
# threshold still applies. The API returns no emissions below 30%.
NATURAL_FOREST_DEFAULT_CANOPY_COVER = 10

# The datasets whose pull sends a canopy cover threshold.
CANOPY_COVER_DATASET_IDS = frozenset(
    {
        TREE_COVER_LOSS_ID,
        TREE_COVER_ID,
        TREE_COVER_LOSS_BY_DRIVER_ID,
        TREE_COVER_LOSS_BY_FIRES_ID,
        FOREST_CARBON_FLUX_ID,
    }
)


def canopy_cover_threshold(
    dataset_id: Optional[int],
    context_layer: Optional[str],
    parameters: Optional[list[dict]],
) -> Optional[int]:
    """The canopy cover threshold (percent) that a pull of the dataset
    sends to the analytics API; None for a dataset without one."""
    if dataset_id not in CANOPY_COVER_DATASET_IDS:
        return None
    canopy_cover = (
        NATURAL_FOREST_DEFAULT_CANOPY_COVER
        if context_layer == "natural_forest"
        else DEFAULT_CANOPY_COVER
    )
    for param in parameters or []:
        if param["name"] == "canopy_cover":
            canopy_cover = int(max(param["values"]))
    return canopy_cover


def _first_list_len(section: Any) -> int:
    if isinstance(section, dict):
        for value in section.values():
            if isinstance(value, list):
                return len(value)
    return 0


# Land GHG Monitoring System (LGMS) returns a per-section result (vegetation,
# mineral_soil, organic_soil, agriculture). Merge it into one flat table with
# unified `category` / `class` dimensions so it flows through the normal
# analysis pipeline as a single table.
LGMS_SECTION_CATEGORY = {
    "vegetation": "vegetation",
    "mineral_soil": "soil",
    "organic_soil": "soil",
    "agriculture": "agriculture",
}
LGMS_MERGED_COLUMNS = [
    "aoi_id",
    "aoi_type",
    "category",
    "class",
    "year",
    "gross_emissions_MgCO2e",
    "gross_removals_MgCO2",
    "net_flux_MgCO2e",
    "area_ha",
]
LGMS_METRIC_COLUMNS = (
    "gross_emissions_MgCO2e",
    "gross_removals_MgCO2",
    "net_flux_MgCO2e",
    "area_ha",
)


def _lgms_row_class(section_name: str, row: dict) -> Any:
    """The merged `class` value: the vegetation land-state verbatim, the
    crop/livestock category for agriculture, or the section name itself for
    soil ('mineral_soil'/'organic_soil' — already the exact class name)."""
    if section_name == "vegetation":
        return row.get("land_state_class")
    if section_name == "agriculture":
        return row.get("category")
    if section_name in ("mineral_soil", "organic_soil"):
        return section_name
    return None


def merge_lgms_sections(raw_data: dict) -> dict:
    """Flatten LGMS's per-section result (vegetation, mineral_soil,
    organic_soil, agriculture) into one column-oriented table with unified
    `category` / `class` columns; metrics absent from a section are filled with
    None. Applied wherever the LGMS result is read (see LAND_GHG_INVENTORY_ID
    checks in the handler's process-response and the analyst's re-fetch)."""
    merged: dict[str, list] = {col: [] for col in LGMS_MERGED_COLUMNS}
    for section_name, columns in raw_data.items():
        keys = list(columns)
        count = len(columns[keys[0]]) if keys else 0
        for i in range(count):
            row = {key: columns[key][i] for key in keys}
            merged["aoi_id"].append(row.get("aoi_id"))
            merged["aoi_type"].append(row.get("aoi_type"))
            merged["category"].append(
                LGMS_SECTION_CATEGORY.get(section_name, section_name)
            )
            merged["class"].append(_lgms_row_class(section_name, row))
            merged["year"].append(row.get("year"))
            for metric in LGMS_METRIC_COLUMNS:
                merged[metric].append(row.get(metric))
    return merged


def _count_and_enrich(raw_data: Any, aois: list[dict]) -> tuple[Any, int]:
    """Count data points and add AOI names (by ``aoi_id``) to a flat result.

    A metric the API does not compute comes as one null for the whole
    column, for example emissions below a 30% canopy threshold. It becomes
    a null per row, so that every column has one value per row.
    """
    count = _first_list_len(raw_data) if isinstance(raw_data, dict) else 0
    if isinstance(raw_data, dict):
        for key, value in raw_data.items():
            if value is None:
                raw_data[key] = [None] * count
    if isinstance(raw_data, dict) and "aoi_id" in raw_data:
        aois_id_to_name = {
            format_id(item["src_id"]): item.get("name", item["src_id"]).split(
                ","
            )[0]
            for item in aois
        }
        raw_data["name"] = [aois_id_to_name[idx] for idx in raw_data["aoi_id"]]
    return raw_data, count


def _parse_retry_after(response: httpx.Response, default: float) -> float:
    """Seconds from a Retry-After header; `default` if absent or not a number
    (e.g. the HTTP-date form), so an odd header never hides the job status."""
    try:
        return float(response.headers.get("Retry-After", default))
    except ValueError:
        return default


def analytics_api_headers() -> dict[str, str]:
    """Headers for every request to the analytics API — Bearer auth
    (WRI_BEARER_TOKEN, now required) plus the environment selector. Read at
    call time so the token isn't captured at import."""
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-environment": (
            "production"
            if os.getenv("GNW_STAGE", "production").strip().lower()
            == "production"
            else "staging"
        ),
        "Authorization": f"Bearer {os.getenv('WRI_BEARER_TOKEN', '')}",
    }


class AnalyticsHandler(DataSourceHandler):
    """Generalized handler for GFW Analytics API endpoints"""

    def __init__(self) -> None:
        # Base URL is env-configurable so evals/local runs can target a
        # non-production analytics API (e.g. http://localhost:8001).
        self.BASE_URL = os.getenv(
            "ANALYTICS_API_BASE_URL",
            "https://analytics.globalnaturewatch.org",
        )

    def can_handle(self, dataset: Any) -> bool:
        """Check if this handler can process the given dataset"""
        return dataset.get("dataset_id") in [
            INTEGRATED_ALERTS_ID,
            NATURAL_LANDS_ID,
            LAND_COVER_CHANGE_ID,
            GRASSLANDS_ID,
            TREE_COVER_LOSS_ID,
            TREE_COVER_GAIN_ID,
            FOREST_CARBON_FLUX_ID,
            TREE_COVER_ID,
            TREE_COVER_LOSS_BY_DRIVER_ID,
            SLUC_EMISSION_FACTORS_ID,
            TREE_COVER_LOSS_BY_FIRES_ID,
            LAND_GHG_INVENTORY_ID,
            VIIRS_FIRE_ALERTS_ID,
        ]

    def _get_aoi_type(self, aoi: Dict, dataset: dict) -> dict[str, str]:
        """Get the type of the AOI"""

        if (
            aoi["subtype"] == "custom-area"
            and dataset.get("dataset_id") in SAVED_CUSTOM_AOI_DATASET_IDS
        ):
            aoi_type = "custom_aoi"
        elif aoi["subtype"] in ADMIN_SUBTYPES:
            aoi_type = "admin"
        elif aoi["subtype"] in NAMED_AOI_TYPES:
            aoi_type = NAMED_AOI_TYPES[aoi["subtype"]]
        elif aoi["subtype"] in GEOMETRY_SUBTYPES:
            # The analytics API has no concession type, so a concession is
            # sent as its geometry, like a custom area.
            # See DistAlertsAnalyticsIn schema
            # in https://analytics.globalnaturewatch.org/docs
            aoi_type = "feature_collection"
        else:
            raise ValueError(f"Unknown AOI subtype: {aoi['subtype']}")

        if aoi_type == "admin":
            return {
                "type": "admin",
                "provider": "gadm",
                "version": "4.1",
            }
        else:
            return {"type": aoi_type}

    async def _read_feature_collection_aoi(self, aois: list[dict]) -> dict:
        """Read the areas' geometries and return them as a feature collection
        AOI."""
        features = []
        for aoi in aois:
            geometry_data = await get_geometry_data(
                aoi.get("source", "custom"), aoi["src_id"]
            )
            if not geometry_data:
                raise ValueError(
                    f"{aoi.get('source', 'custom')} area not found: "
                    f"{aoi['src_id']}"
                )
            features.append(
                {
                    "type": "Feature",
                    "geometry": geometry_data["geometry"],
                    "properties": {
                        "name": geometry_data["name"],
                        "id": geometry_data["src_id"],
                    },
                }
            )
        return {
            "type": "feature_collection",
            "feature_collection": {
                "type": "FeatureCollection",
                "features": features,
            },
        }

    async def _build_payload(
        self,
        dataset: dict,
        aois: list[dict],
        start_date: str,
        end_date: str,
    ) -> Dict:
        """Build the API payload based on dataset type"""
        # Base payload structure common to all endpoints
        aoi_type = self._get_aoi_type(aois[0], dataset)
        # Fix for GADM IDs which come with a _1 suffix
        for aoi in aois:
            if aoi["src_id"][-2:] in ["_1", "_2", "_3", "_4", "_5"]:
                aoi["src_id"] = aoi["src_id"][:-2]

        # Areas sent as geometry (custom areas for most datasets, and
        # concessions) go as a feature collection
        if aoi_type["type"] == "feature_collection":
            base_payload = {
                "aoi": await self._read_feature_collection_aoi(aois)
            }
        else:
            aoi_ids = [format_id(aoi["src_id"]) for aoi in aois]
            base_payload = {
                "aoi": {
                    "type": aoi_type["type"],
                    "ids": aoi_ids,
                }
            }

        logger.debug(f"dataset: {dataset}")

        payload: dict[str, Any]
        if dataset.get("dataset_id") == INTEGRATED_ALERTS_ID:
            context_layer = dataset.get("context_layer")
            land_filter = (
                context_layer
                if context_layer in INTEGRATED_ALERTS_LAND_FILTERS
                else None
            )

            payload = {
                **base_payload,
                "start_date": start_date,
                "end_date": end_date,
                "land_filter": land_filter,
            }

        elif dataset.get("dataset_id") == VIIRS_FIRE_ALERTS_ID:
            payload = {
                **base_payload,
                "start_date": start_date,
                "end_date": end_date,
                "alert_confidence": VIIRS_FIRE_ALERTS_CONFIDENCES,
            }

        elif dataset.get("dataset_id") in [
            NATURAL_LANDS_ID,
            LAND_COVER_CHANGE_ID,
        ]:
            # Natural lands and grasslands don't require date ranges
            payload = base_payload

        elif dataset.get("dataset_id") == GRASSLANDS_ID:
            payload = {
                **base_payload,
                "start_year": start_date[:4],  # Extract year from YYYY-MM-DD
                "end_year": end_date[:4],
            }
        elif dataset.get("dataset_id") in [
            TREE_COVER_LOSS_ID,
            TREE_COVER_LOSS_BY_DRIVER_ID,
            TREE_COVER_LOSS_BY_FIRES_ID,
        ]:
            forest_filter = None

            if dataset.get("context_layer") == "primary_forest":
                forest_filter = "primary_forest"

            elif dataset.get("context_layer") == "intact_forest":
                forest_filter = "intact_forest"

            elif dataset.get("context_layer") == "natural_forest":
                forest_filter = "natural_forest_only"
            intersections = []
            if dataset.get("dataset_id") == TREE_COVER_LOSS_BY_DRIVER_ID:
                intersections = ["driver"]
            if dataset.get("dataset_id") == TREE_COVER_LOSS_BY_FIRES_ID:
                intersections = ["fire"]

            payload = {
                **base_payload,
                "start_year": start_date[:4],
                "end_year": end_date[:4],
                "forest_filter": forest_filter,
                "intersections": intersections,
            }
        elif dataset.get("dataset_id") == TREE_COVER_GAIN_ID:
            # Tree cover gain is only available in 5-year intervals
            start_year = int(start_date[:4]) - int(start_date[:4]) % 5
            end_year = int(end_date[:4]) - int(end_date[:4]) % 5
            if start_year == end_year:
                end_year += 5

            forest_filter = None
            if dataset.get("context_layer") == "primary_forest":
                forest_filter = "primary_forest"

            payload = {
                **base_payload,
                "start_year": str(max(2000, start_year)),
                "end_year": str(max(2005, end_year)),
                "forest_filter": forest_filter,
            }
        elif dataset.get("dataset_id") == FOREST_CARBON_FLUX_ID:
            payload = {
                **base_payload,
            }
        elif dataset.get("dataset_id") == LAND_GHG_INVENTORY_ID:
            # AOI only — the endpoint returns the full series (vegetation by
            # year + agriculture snapshot) with no date filter.
            payload = {
                **base_payload,
            }
        elif dataset.get("dataset_id") == TREE_COVER_ID:
            forest_filter = None
            if dataset.get("context_layer") == "primary_forest":
                forest_filter = "primary_forest"

            payload = {
                **base_payload,
                "forest_filter": forest_filter,
            }
        elif dataset.get("dataset_id") == SLUC_EMISSION_FACTORS_ID:
            payload = {
                **base_payload,
                "gas_types": SLUC_GAS_TYPES,
                "crop_types": SLUC_CROPS,
                "start_year": start_date[:4],
                "end_year": end_date[:4],
            }
        else:
            raise ValueError(
                f"Unknown dataset ID: {dataset.get('dataset_id')}"
            )

        canopy_cover = canopy_cover_threshold(
            dataset.get("dataset_id"),
            dataset.get("context_layer"),
            dataset.get("parameters"),
        )
        if canopy_cover is not None:
            payload = {**payload, "canopy_cover": canopy_cover}

        return payload

    async def _request_analysis(
        self, endpoint_url: str, headers: dict, payload: dict, aois: list[dict]
    ) -> httpx.Response:
        """Post an analysis request, sending saved custom areas again as their
        geometry if the analytics API doesn't have them yet."""
        async with httpx.AsyncClient(
            timeout=ANALYTICS_REQUEST_TIMEOUT_SECONDS
        ) as client:
            response = await client.post(
                endpoint_url, headers=headers, json=payload
            )
            if (
                response.status_code == 404
                and payload["aoi"]["type"] == "custom_aoi"
            ):
                # A just-saved area may not have reached the analytics API yet.
                logger.warning(
                    "Saved custom areas not found by the analytics API; "
                    f"sending their geometry instead: {payload['aoi']['ids']}"
                )
                geometry_payload = {
                    **payload,
                    "aoi": await self._read_feature_collection_aoi(aois),
                }
                response = await client.post(
                    endpoint_url, headers=headers, json=geometry_payload
                )
        return response

    async def _failed_job_message(self, resource_link: str) -> str | None:
        """The reason the analytics API gives for a failed job, or None when it
        can't be read. Best effort: the pull has failed either way."""
        try:
            async with httpx.AsyncClient(
                timeout=ANALYTICS_REQUEST_TIMEOUT_SECONDS
            ) as client:
                response = await client.get(
                    resource_link, headers=analytics_api_headers()
                )
            if response.status_code >= 400:
                return None
            return (response.json().get("data") or {}).get("message")
        except Exception as e:
            logger.warning(
                f"Could not read the failed job {resource_link}: {e}"
            )
            return None

    async def _poll_for_completion(
        self,
        resource_link: str,
        timeout: float = POLL_TIMEOUT_SECONDS,
    ) -> str | None:
        """Poll the resource link (GET) until the job is done or `timeout` passes.

        Returns None once the job has completed, otherwise an error message.

        The GET response wraps the job state: the top-level ``status`` is always
        "success", the job's own status is under ``data.status``. The API sets
        ``Retry-After`` on this endpoint while the job is still running; we wait
        that long between polls (1s if absent).
        """
        deadline = monotonic() + timeout
        attempt = 0

        while True:
            attempt += 1
            logger.info(f"Polling attempt {attempt}")
            wait = POLL_DEFAULT_INTERVAL_SECONDS

            try:
                async with httpx.AsyncClient() as client:
                    response = await client.get(
                        resource_link, headers=analytics_api_headers()
                    )
                wait = _parse_retry_after(response, wait)
                if response.status_code >= 400:
                    logger.warning(
                        f"Poll attempt {attempt} failed with status {response.status_code}"
                    )
                else:
                    job = response.json().get("data") or {}
                    status = job.get("status")
                    logger.info(
                        f"Poll attempt {attempt}, Status = {status}, Message = {job.get('message')}"
                    )

                    if status in ["success", "saved"]:
                        logger.info(
                            f"Request completed successfully after {attempt} polling attempts"
                        )
                        return None
                    elif status in ["failed", "error"]:
                        msg = f"Request failed with status: {status} ({job.get('message')}) for {resource_link}"
                        logger.error(msg)
                        return msg

            except Exception as e:
                logger.warning(
                    f"Poll attempt {attempt} failed with error: {e}"
                )

            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(wait, remaining))

        msg = f"Timed out after {timeout:.0f}s ({attempt} polling attempts) waiting for {resource_link}"
        logger.warning(msg)
        return msg

    async def _process_response_data(
        self,
        result: Dict,
        aois: list[dict],
        dataset: dict,
    ) -> tuple[Any, int, str, str]:
        """Process the response data based on dataset type."""

        if "data" not in result:
            raise ValueError(f"Response missing 'data' key: {result}")

        data_section = result["data"]

        if "link" not in data_section:
            raise ValueError(
                f"Data response missing 'link' key: {data_section}"
            )

        download_link = data_section["link"]
        async with httpx.AsyncClient(
            timeout=ANALYTICS_REQUEST_TIMEOUT_SECONDS
        ) as client:
            response = await client.get(
                download_link, headers=analytics_api_headers()
            )
            data = response.json()

        if "data" not in data:
            raise ValueError(
                f"Response missing 'result' key in response: {data}"
            )
        if "result" not in data["data"]:
            raise ValueError(
                f"Response missing 'result' key in data section: {data['data']}"
            )

        raw_data = data["data"]["result"]

        # LGMS returns a per-section result; flatten it into one table so it
        # flows through the normal single-table analysis path.
        if dataset.get("dataset_id") == LAND_GHG_INVENTORY_ID:
            raw_data = merge_lgms_sections(raw_data)
        raw_data, data_points_count = _count_and_enrich(raw_data, aois)
        message_detail = f"Found {data_points_count} data points"
        analytics_url = result["data"]["link"]

        return raw_data, data_points_count, message_detail, analytics_url

    async def pull_data(
        self,
        query: str,
        dataset: dict,
        start_date: str,
        end_date: str,
        change_over_time_query: bool,
        aois: list[dict],
    ) -> DataPullResult:
        # SLUC emission factors are only available for GADM levels 0, 1, and 2
        if (
            dataset.get("dataset_id") == SLUC_EMISSION_FACTORS_ID
            and aois[0]["subtype"] not in SLUC_GADM_LEVELS
        ):
            msg = f"Can not pull data for aoi {aois[0].get('name', '')}. Subtype {aois[0]['subtype']} not supported for SLUC emission factors data, it is only available for GADM admin areas."
            return DataPullResult(
                success=False,
                data=None,
                message=msg,
                data_points_count=0,
                analytics_api_url=None,
            )
        # Custom areas and concessions go to the API as geometries, which
        # some datasets and context layers do not support.
        if any(aoi["subtype"] in GEOMETRY_SUBTYPES for aoi in aois) and (
            dataset.get("dataset_id") in GEOMETRY_UNSUPPORTED_IDS
            or dataset.get("context_layer")
            in GEOMETRY_UNSUPPORTED_CONTEXT_LAYERS
        ):
            layer = dataset.get("context_layer")
            msg = (
                "This dataset"
                + (
                    f" with the {layer} context layer"
                    if layer in GEOMETRY_UNSUPPORTED_CONTEXT_LAYERS
                    else ""
                )
                + " is not available for custom areas or concessions. "
                "Choose a different dataset or context layer, or an admin "
                "area, protected area, key biodiversity area or indigenous "
                "land."
            )
            return DataPullResult(
                success=False,
                data=None,
                message=msg,
                data_points_count=0,
                analytics_api_url=None,
            )
        try:
            # Hydrate selected dataset with full metadata
            dataset_full = [
                ds
                for ds in DATASETS
                if ds["dataset_id"] == dataset.get("dataset_id")
            ]
            # The catalog's `parameters` lists every value a parameter
            # allows, not a choice. Only the selection may set them, so a
            # selection without them gets the default canopy cover, not the
            # highest allowed value.
            dataset = {**dataset_full[0], "parameters": None} | dataset

            # Get the appropriate endpoint URL
            if (
                dataset.get("dataset_id") == LAND_COVER_CHANGE_ID
                and not change_over_time_query
            ):
                endpoint_url = (
                    self.BASE_URL
                    + "/v0/land_change/land_cover_composition/analytics"
                )
            else:
                endpoint_url = (
                    self.BASE_URL + dataset["analytics_api_endpoint"]
                )

            # Build the payload based on dataset type
            payload = await self._build_payload(
                dataset, aois, start_date, end_date
            )

            headers = analytics_api_headers()
            redacted_headers = {**headers, "Authorization": "Bearer ***"}
            # Debug logging for payload (bearer token redacted above)
            logger.info(
                f"Analytics API Request - Dataset: {dataset.get('dataset_name')}"
            )
            logger.info(f"Analytics API Request - URL: {endpoint_url}")
            logger.info(f"Analytics API Request - Headers: {redacted_headers}")
            logger.info(f"Analytics API Request - Payload: {payload}")

            response = await self._request_analysis(
                endpoint_url, headers, payload, aois
            )

            # Debug logging for response
            logger.info(
                f"Analytics API Response - Status Code: {response.status_code}"
            )
            logger.info(
                f"Analytics API Response - Headers: {dict(response.headers)}"
            )
            logger.info(f"Analytics API Response - Raw Text: {response.text}")

            try:
                result = response.json()
                logger.info(f"Analytics API Response - Parsed JSON: {result}")
            except Exception as json_error:
                error_msg = f"Failed to parse JSON response from Analytics API. Status: {response.status_code}, Text: {response.text}, Error: {json_error}"
                logger.error(error_msg)
                return DataPullResult(
                    success=False,
                    data=None,
                    message=error_msg,
                    analytics_api_url=None,
                )

            # Check if status key exists before accessing it
            if "status" not in result:
                error_msg = f"Analytics API response missing 'status' key. Available keys: {list(result.keys())}, Full response: {result}"
                logger.error(error_msg)
                return DataPullResult(
                    success=False,
                    data=None,
                    message=error_msg,
                    analytics_api_url=None,
                )

            # Handle pending status with retry logic
            aoi_names = ", ".join(
                [aoi.get("name", aoi["src_id"]) for aoi in aois]
            )
            if result["status"] == "pending":
                logger.info(
                    "Analytics request is pending, will retry with polling..."
                )
                poll_error = await self._poll_for_completion(
                    result["data"]["link"]
                )
                if poll_error:
                    error_msg = f"Failed to get completed result after polling for {aoi_names}. Reason: {poll_error}"
                    logger.error(error_msg)
                    return DataPullResult(
                        success=False,
                        data=None,
                        message=error_msg,
                        data_points_count=0,
                        analytics_api_url=None,
                        permanent_failure=_is_permanent_failure(poll_error),
                    )
                else:
                    (
                        raw_data,
                        data_points_count,
                        message_detail,
                        analytics_url,
                    ) = await self._process_response_data(
                        result, aois, dataset
                    )
                    return DataPullResult(
                        success=True,
                        data=raw_data,
                        message=f"Successfully pulled {dataset.get('dataset_name')} data from GFW Analytics for {aoi_names}. {message_detail}.",
                        data_points_count=data_points_count,
                        analytics_api_url=analytics_url,
                        canopy_cover=payload.get("canopy_cover"),
                    )
            elif result["status"] in ["success", "saved"]:
                (
                    raw_data,
                    data_points_count,
                    message_detail,
                    analytics_url,
                ) = await self._process_response_data(result, aois, dataset)
                return DataPullResult(
                    success=True,
                    data=raw_data,
                    message=f"Successfully pulled {dataset.get('dataset_name')} data from GFW Analytics for {aoi_names}. {message_detail}.",
                    data_points_count=data_points_count,
                    analytics_api_url=analytics_url,
                    canopy_cover=payload.get("canopy_cover"),
                )
            else:
                link = (result.get("data") or {}).get("link")
                # A repeated request gets the failed job back with no reason,
                # so read the reason from the job.
                job_message = (
                    await self._failed_job_message(link)
                    if result["status"] == "failed" and link
                    else None
                )
                error_msg = f"Failed to pull {dataset.get('dataset_name')} data from GFW Analytics for {aoi_names} - URL: {endpoint_url}, payload: {payload}, response: {response.text}"
                if job_message:
                    error_msg += f", reason: {job_message}"
                logger.error(error_msg)
                return DataPullResult(
                    success=False,
                    data=None,
                    message=error_msg,
                    analytics_api_url=link,
                    data_points_count=0,
                    permanent_failure=_is_permanent_failure(job_message),
                )

        except Exception as e:
            error_msg = f"Failed to pull {dataset.get('dataset_name')} data from Analytics API: {e}"
            logger.error(error_msg, exc_info=True)
            return DataPullResult(
                success=False,
                data=None,
                message=error_msg,
                analytics_api_url=None,
            )
