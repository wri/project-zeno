"""The user's dashboards, the area each covers and whether alerts are
monitored for it, with each area named as the analytics API names it."""

import json
from dataclasses import dataclass
from typing import Optional, Protocol
from uuid import UUID

from src.agent.datasets.handlers.analytics_handler import (
    ADMIN_SUBTYPES,
    NAMED_AOI_TYPES,
)
from src.shared.geocoding_helpers import format_id


@dataclass(frozen=True)
class MonitoredDashboard:
    id: UUID
    name: str
    # The dashboard's area as stored: source, src_id, subtype and name.
    aoi: dict
    # Datasets the owner gets alert emails for.
    monitored_datasets: tuple[str, ...]
    # Monitoring needs an integrated alerts widget on the dashboard.
    can_be_monitored: bool


class MonitoredDashboardRepository(Protocol):
    async def list_for_user(
        self, user_id: str
    ) -> list[MonitoredDashboard]: ...

    async def get_for_user(
        self, user_id: str, dashboard_id: str
    ) -> Optional[MonitoredDashboard]: ...


def analytics_area(aoi: dict) -> Optional[dict]:
    """The area as the analytics API names it, or None for an area it only
    takes as a geometry, such as a concession."""
    subtype = aoi["subtype"]
    if subtype in ADMIN_SUBTYPES:
        return {"type": "admin", "ids": [format_id(aoi["src_id"])]}
    if subtype in NAMED_AOI_TYPES:
        return {"type": NAMED_AOI_TYPES[subtype], "ids": [aoi["src_id"]]}
    if subtype == "custom-area":
        return {"type": "custom_aoi", "ids": [aoi["src_id"]]}
    return None


def describe(dashboard: MonitoredDashboard) -> dict:
    return {
        "id": str(dashboard.id),
        "link": f"/dashboards/{dashboard.id}",
        "name": dashboard.name,
        "area_name": dashboard.aoi["name"],
        "aoi": analytics_area(dashboard.aoi),
        "monitored_datasets": list(dashboard.monitored_datasets),
        "can_be_monitored": dashboard.can_be_monitored,
    }


class MonitoredDashboards:
    def __init__(self, repository: MonitoredDashboardRepository):
        self.repository = repository

    async def list(self, user_id: str) -> str:
        dashboards = await self.repository.list_for_user(user_id)
        if not dashboards:
            return "The user has no dashboards."
        return json.dumps(
            {"dashboards": [describe(dashboard) for dashboard in dashboards]}
        )

    async def get(self, user_id: str, dashboard_id: str) -> str:
        """One of the user's dashboards; any other reads as not found."""
        dashboard = await self.repository.get_for_user(user_id, dashboard_id)
        if dashboard is None:
            return "Dashboard not found."
        return json.dumps(describe(dashboard))
