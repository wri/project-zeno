"""Every user's dashboard areas, for the analytics pipelines that precompute
alerts for them."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from uuid import UUID

from src.api.services.subscription import AoiType


@dataclass(frozen=True)
class DashboardArea:
    """A dashboard's area, named as the analytics API names it."""

    dashboard_id: UUID
    aoi_type: AoiType
    aoi_id: str


class DashboardAreaRepository(ABC):
    @abstractmethod
    async def list_areas(
        self, eligible_for_subscription: bool
    ) -> list[DashboardArea]:
        """List the areas of every user's dashboards with this eligibility."""
