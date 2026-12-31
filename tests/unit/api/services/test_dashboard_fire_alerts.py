import asyncio
from datetime import date, timedelta
from uuid import uuid4

import pytest

from src.api.services.dashboard_alerts import AlertsUnavailableError
from src.api.services.dashboard_fire_alerts import (
    DashboardFireAlerts,
    DashboardFireAlertsService,
)
from src.api.services.fire_alerts_list import FireAlertsDay, FireAlertsList

PARANA = {"source": "gadm", "src_id": "BRA.16_1", "subtype": "state-province"}
PARA = {"source": "gadm", "src_id": "BRA.14_1", "subtype": "state-province"}
CURITIBA = {
    "source": "gadm",
    "src_id": "BRA.16.137.1_1",
    "subtype": "municipality",
}
MY_AREA = {
    "source": "custom",
    "src_id": "b89bcc67-fcbd-4cf8-8d08-38efdcba0cd2",
    "subtype": "custom-area",
}
LATEST = date(2026, 12, 22)


class FakeFireAlerts:
    """Every day of the last 30 has 1 low, 2 nominal and 3 high detections."""

    def __init__(self, failing=(), hanging=()):
        self.failing = set(failing)
        self.hanging = set(hanging)
        self.calls = []

    async def list(self, aoi):
        self.calls.append(aoi["src_id"])
        if aoi["src_id"] in self.hanging:
            await asyncio.Event().wait()
        if aoi["src_id"] in self.failing:
            raise AlertsUnavailableError("timed out")
        return FireAlertsList(
            data_to=LATEST,
            latest_alert_date=LATEST,
            start_date=LATEST - timedelta(days=29),
            end_date=LATEST,
            rows=[
                FireAlertsDay(LATEST - timedelta(days=n), 1, 2, 3)
                for n in range(30)
            ],
        )


@pytest.mark.asyncio
async def test_summarize_without_dashboards_pulls_nothing():
    fires = FakeFireAlerts()

    report = await DashboardFireAlertsService(fires).summarize({})

    assert fires.calls == []
    assert report.dashboards == {}
    assert (report.start_date, report.end_date) == (None, None)


@pytest.mark.asyncio
async def test_summarize_counts_a_week_of_high_and_nominal_fires():
    dashboard = uuid4()

    report = await DashboardFireAlertsService(FakeFireAlerts()).summarize(
        {dashboard: PARANA}
    )

    assert (report.start_date, report.end_date) == (date(2026, 12, 16), LATEST)
    assert report.dashboards == {
        dashboard: DashboardFireAlerts(fire_alerts=35)
    }


@pytest.mark.asyncio
async def test_summarize_pulls_a_shared_area_once_and_skips_unsupported():
    fires = FakeFireAlerts()

    await DashboardFireAlertsService(fires).summarize(
        {
            uuid4(): PARANA,
            uuid4(): PARANA,
            uuid4(): {**CURITIBA, "subtype": "river-basin"},
            uuid4(): None,
        }
    )

    assert fires.calls == ["BRA.16_1"]


@pytest.mark.asyncio
async def test_summarize_keeps_the_other_counts_when_an_area_fails():
    failed, slow, fine = uuid4(), uuid4(), uuid4()
    fires = FakeFireAlerts(failing=["BRA.14_1"], hanging=[MY_AREA["src_id"]])

    report = await DashboardFireAlertsService(
        fires, timeout_seconds=0.05
    ).summarize({failed: PARA, slow: MY_AREA, fine: PARANA})

    assert report.dashboards[fine] == DashboardFireAlerts(fire_alerts=35)
    for dashboard in (failed, slow):
        assert report.dashboards[dashboard].fire_alerts is None
        assert "fire_alerts" in report.dashboards[dashboard].errors
