"""VIIRS fire alerts in one area, one row per day of the period.

The live fire alerts list on a dashboard (``POST /api/fire-alerts/list``)
reads this. Each call is one analytics pull, which the analytics API caches
by payload.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

import httpx

from src.agent.datasets.config import DATASETS
from src.agent.datasets.handlers.analytics_handler import (
    ANALYTICS_ADMIN_SUBTYPES,
    NAMED_AOI_TYPES,
    VIIRS_FIRE_ALERTS_ID,
)
from src.agent.datasets.handlers.base import DataSourceHandler
from src.api.services.alerts_list import (
    InvalidWindowError,
    LatestAlertDateSource,
    UnsupportedAreaError,
)
from src.api.services.dashboard_alerts import (
    AlertsUnavailableError,
    read_latest_alert_date,
)
from src.api.services.fire_alerts_counts import count_fire_alerts_by_day

# The analytics API counts fires in GADM levels 0 to 2 from precomputed
# results, and in the other areas from their geometry.
FIRE_ALERTS_SUBTYPES = (
    *ANALYTICS_ADMIN_SUBTYPES,
    *NAMED_AOI_TYPES,
    "custom-area",
)
# The period when the caller gives no start date, both ends counted.
FIRE_ALERTS_LIST_DEFAULT_DAYS = 30
# The data holds this many days, to its newest day.
FIRE_ALERTS_KEPT_DAYS = next(
    ds["rolling_days"]
    for ds in DATASETS
    if ds["dataset_id"] == VIIRS_FIRE_ALERTS_ID
)
FIRE_ALERTS_LATEST_DATE_PATH = "/v0/land_change/viirs_fire_alerts/latest"


@dataclass(frozen=True)
class FireAlertsDay:
    alert_date: date
    low: int
    nominal: int
    high: int

    @property
    def total(self) -> int:
        return self.low + self.nominal + self.high


@dataclass(frozen=True)
class FireAlertsList:
    # The area's latest day with any fire alert in the period; None when
    # there is none.
    data_to: Optional[date]
    # The dataset's latest alert date, which the default period ends on.
    latest_alert_date: date
    # The period pulled, clamped to the data.
    start_date: date
    end_date: date
    # Every day of the period, newest first.
    rows: list[FireAlertsDay]

    @property
    def total_alert_count(self) -> int:
        return sum(row.total for row in self.rows)


class FireAlertsListService:
    """One area's daily fire alert counts over a period, from one analytics
    pull."""

    def __init__(
        self, handler: DataSourceHandler, latest: LatestAlertDateSource
    ):
        self.handler = handler
        self.latest = latest

    async def list(
        self,
        aoi: dict,
        start: Optional[date] = None,
        end: Optional[date] = None,
    ) -> FireAlertsList:
        """List the fire alert counts in ``aoi`` (``source``, ``src_id``,
        ``subtype``) per day.

        The period ends on the latest alert date at the latest. Raises
        ``UnsupportedAreaError`` or ``InvalidWindowError`` before any pull,
        and ``AlertsUnavailableError`` when the latest date cannot be read,
        the pull fails or its result cannot be read.
        """
        if aoi.get("subtype") not in FIRE_ALERTS_SUBTYPES:
            raise UnsupportedAreaError(
                f"The fire alerts list is not available for "
                f"{aoi.get('subtype')!r} areas. It is available for "
                "countries, states or provinces, districts, protected areas, "
                "key biodiversity areas, indigenous lands and custom areas."
            )
        latest = await self.latest.latest_alert_date()
        first_kept = latest - timedelta(days=FIRE_ALERTS_KEPT_DAYS - 1)
        end = min(end or latest, latest)
        start = max(
            start or end - timedelta(days=FIRE_ALERTS_LIST_DEFAULT_DAYS - 1),
            first_kept,
        )
        if start > end:
            raise InvalidWindowError(
                f"The start date {start} is after the end date {end}, once "
                "both are limited to the dates the fire alerts data covers."
            )
        result = await self.handler.pull_data(
            query="",
            # As the chart's pull sends it, so a template build shares one.
            dataset={"dataset_id": VIIRS_FIRE_ALERTS_ID, "parameters": None},
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            change_over_time_query=False,
            # A copy: the handler strips the GADM suffix of its input.
            aois=[dict(aoi)],
        )
        if not result.success:
            raise AlertsUnavailableError(result.message)
        counts = count_fire_alerts_by_day(result.data, start, end)
        days_with_alerts = counts.index[counts.sum(axis=1) > 0]
        return FireAlertsList(
            data_to=max(days_with_alerts, default=None),
            latest_alert_date=latest,
            start_date=start,
            end_date=end,
            rows=[
                FireAlertsDay(
                    alert_date=day,
                    low=int(row.low),
                    nominal=int(row.nominal),
                    high=int(row.high),
                )
                for day, row in counts.iterrows()
            ],
        )


class AnalyticsFireAlertsLatestDate:
    """The latest day in the analytics API's fire alerts data, which holds
    complete UTC days only."""

    def __init__(
        self,
        base_url: str,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.base_url = base_url
        self.transport = transport

    async def latest_alert_date(self) -> date:
        return await read_latest_alert_date(
            self.base_url + FIRE_ALERTS_LATEST_DATE_PATH, self.transport
        )
