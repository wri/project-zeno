"""High and nominal confidence VIIRS fire alerts in each dashboard's AOI, in
the week ending on the latest fire alert date."""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional, Protocol
from uuid import UUID

from src.agent.datasets.handlers.analytics_handler import FIRE_ALERTS_SUBTYPES
from src.api.services.dashboard_alerts import (
    SINGLE_AREA_TIMEOUT_SECONDS,
    AlertsUnavailableError,
    distinct_aois,
    period_ending,
    within_limits,
)
from src.api.services.fire_alerts_list import FireAlertsList
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

# The confidence levels that count as new fires, as the banner counts them.
NEW_FIRE_CONFIDENCES = ("nominal", "high")


@dataclass(frozen=True)
class DashboardFireAlerts:
    fire_alerts: Optional[int]
    errors: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FireAlertsReport:
    # The counted week; both None when nothing was counted.
    start_date: Optional[date]
    end_date: Optional[date]
    dashboards: dict[UUID, DashboardFireAlerts]


class FireAlertsSource(Protocol):
    async def list(self, aoi: dict) -> FireAlertsList:
        """The area's fire alerts over the default period."""
        ...


def unavailable() -> DashboardFireAlerts:
    return DashboardFireAlerts(
        fire_alerts=None,
        errors={"fire_alerts": "Fire alerts data is unavailable"},
    )


class DashboardFireAlertsService:
    def __init__(
        self,
        source: FireAlertsSource,
        timeout_seconds: float = SINGLE_AREA_TIMEOUT_SECONDS,
    ):
        self.source = source
        self.timeout_seconds = timeout_seconds

    async def summarize(
        self, aoi_by_dashboard: dict[UUID, Optional[dict]]
    ) -> FireAlertsReport:
        """The new fire alerts of each dashboard with a supported area. A
        dashboard whose alerts cannot be had is unavailable."""
        supported = {
            dashboard_id: aoi
            for dashboard_id, aoi in aoi_by_dashboard.items()
            if aoi is not None and aoi["subtype"] in FIRE_ALERTS_SUBTYPES
        }
        aois = distinct_aois(supported.values())
        # ponytail: one request per area, admin areas included; batch GADM
        # levels 0 to 2 if a page of dashboards is slow.
        done = await within_limits(
            {aoi["src_id"]: aoi for aoi in aois},
            self._count,
            self.timeout_seconds,
            "dashboard_fire_alerts_timeout",
        )
        counted = {src_id: result for src_id, result in done.items() if result}
        end = max((latest for _, latest in counted.values()), default=None)
        return FireAlertsReport(
            start_date=period_ending(end)[0] if end else None,
            end_date=end,
            dashboards={
                dashboard_id: (
                    DashboardFireAlerts(fire_alerts=counted[aoi["src_id"]][0])
                    if aoi["src_id"] in counted
                    else unavailable()
                )
                for dashboard_id, aoi in supported.items()
            },
        )

    async def _count(self, aoi: dict) -> Optional[tuple[int, date]]:
        """The area's new fire alerts and the latest date they run to, or
        None when they cannot be had."""
        try:
            fires = await self.source.list(aoi)
        except AlertsUnavailableError as error:
            logger.warning(
                "dashboard_fire_alerts_unavailable", error=str(error)
            )
            return None
        start, _ = period_ending(fires.latest_alert_date)
        count = sum(
            getattr(row, confidence)
            for row in fires.rows
            if row.alert_date >= start
            for confidence in NEW_FIRE_CONFIDENCES
        )
        return count, fires.latest_alert_date
