"""Tests for POST /api/fire-alerts/list with the fire alerts service faked."""

import asyncio
from datetime import date, datetime

import httpx
import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth.dependencies import require_auth
from src.api.routers import fire_alerts as fire_alerts_router
from src.api.schemas import UserModel
from src.api.services.alerts_list import (
    InvalidWindowError,
    UnsupportedAreaError,
)
from src.api.services.dashboard_alerts import (
    AlertsUnavailableError,
    UnexpectedAlertsDataError,
)
from src.api.services.fire_alerts_list import (
    AnalyticsFireAlertsLatestDate,
    FireAlertsDay,
    FireAlertsList,
)

TODAY = date(2026, 12, 9)
BODY = {
    "source": "gadm",
    "src_id": "BRA.16.137_2",
    "subtype": "district-county",
    "start_date": "2026-12-06",
    "end_date": "2026-12-07",
}
FIRES = FireAlertsList(
    data_to=date(2026, 12, 7),
    latest_alert_date=date(2026, 12, 7),
    start_date=date(2026, 12, 6),
    end_date=date(2026, 12, 7),
    rows=[
        FireAlertsDay(date(2026, 12, 7), low=1, nominal=7, high=2),
        FireAlertsDay(date(2026, 12, 6), low=0, nominal=0, high=0),
    ],
)
UPSTREAM = "Failed to pull ... payload: {'aoi': ...}, response: secret"


class FakeService:
    def __init__(self, result=FIRES, error=None, delay=0.0):
        self.result = result
        self.error = error
        self.delay = delay
        self.calls = []

    async def list(self, aoi, start=None, end=None, *, today):
        self.calls.append(
            {"aoi": aoi, "start": start, "end": end, "today": today}
        )
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.result


def _post(service, body=BODY):
    app = FastAPI()
    app.include_router(fire_alerts_router.router)
    app.dependency_overrides[require_auth] = lambda: UserModel(
        id="u1",
        name="User",
        email="user@example.org",
        created_at=datetime(2026, 1, 1),
        updated_at=datetime(2026, 1, 1),
    )
    app.dependency_overrides[
        fire_alerts_router.get_fire_alerts_list_service
    ] = lambda: service
    app.dependency_overrides[fire_alerts_router.get_today] = lambda: TODAY
    return TestClient(app).post("/api/fire-alerts/list", json=body)


def test_lists_the_fire_alert_days():
    service = FakeService()

    response = _post(service)

    assert response.status_code == 200
    assert response.json() == {
        "data_to": "2026-12-07",
        "latest_alert_date": "2026-12-07",
        "start_date": "2026-12-06",
        "end_date": "2026-12-07",
        "total_alert_count": 10,
        "rows": [
            {
                "alert_date": "2026-12-07",
                "low": 1,
                "nominal": 7,
                "high": 2,
                "total": 10,
            },
            {
                "alert_date": "2026-12-06",
                "low": 0,
                "nominal": 0,
                "high": 0,
                "total": 0,
            },
        ],
    }
    (call,) = service.calls
    assert call == {
        "aoi": {
            "source": "gadm",
            "src_id": "BRA.16.137_2",
            "subtype": "district-county",
        },
        "start": date(2026, 12, 6),
        "end": date(2026, 12, 7),
        "today": TODAY,
    }


def test_the_dates_are_optional():
    service = FakeService()
    body = {k: BODY[k] for k in ("source", "src_id", "subtype")}

    assert _post(service, body).status_code == 200
    assert (service.calls[0]["start"], service.calls[0]["end"]) == (None, None)


def test_the_service_reads_the_latest_date_of_the_fire_alerts_data():
    service = fire_alerts_router.get_fire_alerts_list_service()

    assert isinstance(service.latest, AnalyticsFireAlertsLatestDate)


@pytest.mark.asyncio
@pytest.mark.usefixtures("clear_latest_alert_date_cache")
async def test_the_latest_date_comes_from_the_fire_alerts_endpoint():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(
            200, json={"data": {"alert_date": "2026-12-08", "version": "v1"}}
        )

    latest = AnalyticsFireAlertsLatestDate(
        "https://analytics.test", transport=httpx.MockTransport(handle)
    )

    assert await latest.latest_alert_date() == date(2026, 12, 8)
    (request,) = requests
    assert request.url.path == "/v0/land_change/viirs_fire_alerts/latest"


@pytest.mark.parametrize(
    "error",
    [
        UnsupportedAreaError("Not for 'protected-area' areas."),
        InvalidWindowError("The start date is after the end date."),
    ],
    ids=["unsupported-area", "invalid-period"],
)
def test_a_request_the_service_refuses_is_422_with_its_message(error):
    response = _post(FakeService(error=error))

    assert response.status_code == 422
    assert response.json() == {"detail": str(error)}


def test_a_land_filter_is_not_taken():
    service = FakeService()

    response = _post(service, {**BODY, "land_filter": "natural_lands"})

    assert response.status_code == 422
    assert service.calls == []


@pytest.mark.parametrize(
    "error, event",
    [
        (AlertsUnavailableError(UPSTREAM), "fire_alerts_list_unavailable"),
        (
            UnexpectedAlertsDataError(UPSTREAM),
            "fire_alerts_list_unexpected_data",
        ),
    ],
    ids=["failed-pull", "unreadable-result"],
)
def test_an_analytics_failure_is_502_with_a_fixed_message(error, event):
    with structlog.testing.capture_logs() as logs:
        response = _post(FakeService(error=error))

    assert response.status_code == 502
    assert response.json() == {
        "detail": fire_alerts_router.FIRE_ALERTS_UNAVAILABLE_MESSAGE
    }
    assert "secret" not in response.text
    (record,) = [r for r in logs if r["event"] == event]
    assert record["src_id"] == "BRA.16.137_2"


def test_a_slow_analytics_answer_is_502(monkeypatch):
    monkeypatch.setattr(
        fire_alerts_router, "ALERTS_LIST_TIMEOUT_SECONDS", 0.01
    )

    with structlog.testing.capture_logs() as logs:
        response = _post(FakeService(delay=1.0))

    assert response.status_code == 502
    assert [r for r in logs if r["event"] == "fire_alerts_list_timeout"]
