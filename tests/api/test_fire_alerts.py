"""Tests for POST /api/fire-alerts/list through the app, with the analytics
pull faked."""

from datetime import date

import pytest

from src.api.app import app
from src.api.routers.fire_alerts import get_fire_alerts_list_service
from src.api.services.fire_alerts_list import FireAlertsListService
from tests.api.test_dashboards import AUTH, _create_user
from tests.unit.api.services.test_alerts_list import FakeHandler, FakeLatest

DISTRICT = {
    "source": "gadm",
    "src_id": "BRA.16.137_2",
    "subtype": "district-county",
}
CUSTOM_AREA = {
    "source": "custom",
    "src_id": "9f1c2b7e-0000-4000-8000-000000000001",
    "subtype": "custom-area",
}
PROTECTED_AREA = {
    "source": "wdpa",
    "src_id": "555625448",
    "subtype": "protected-area",
}
KEY_BIODIVERSITY_AREA = {
    "source": "kba",
    "src_id": "8111",
    "subtype": "key-biodiversity-area",
}
INDIGENOUS_LAND = {
    "source": "landmark",
    "src_id": "MEX11287",
    "subtype": "indigenous-and-community-land",
}
DATA = {
    "alert_date": ["2026-12-06", "2026-12-06", "2026-12-08"],
    "alert_confidence": ["nominal", "high", "low"],
    "alert_count": [4, 1, 9],
}


@pytest.fixture
def fake_fire_alerts_list_service():
    app.dependency_overrides[get_fire_alerts_list_service] = lambda: (
        FireAlertsListService(FakeHandler(DATA), FakeLatest(date(2026, 12, 8)))
    )
    yield
    app.dependency_overrides.pop(get_fire_alerts_list_service, None)


@pytest.mark.asyncio
async def test_fire_alerts_list_requires_auth(
    client, fake_fire_alerts_list_service
):
    response = await client.post("/api/fire-alerts/list", json=DISTRICT)

    assert response.status_code == 401


@pytest.mark.parametrize(
    "aoi",
    [
        DISTRICT,
        CUSTOM_AREA,
        PROTECTED_AREA,
        KEY_BIODIVERSITY_AREA,
        INDIGENOUS_LAND,
    ],
    ids=["admin", "custom", "protected", "key-biodiversity", "indigenous"],
)
@pytest.mark.asyncio
async def test_fire_alerts_list(
    client, auth_override, fake_fire_alerts_list_service, aoi
):
    user = await _create_user(f"fire-alerts-{aoi['subtype']}")
    auth_override(user.id)

    response = await client.post(
        "/api/fire-alerts/list", headers=AUTH, json=aoi
    )

    assert response.status_code == 200
    body = response.json()
    assert (
        body["start_date"],
        body["end_date"],
        body["latest_alert_date"],
    ) == (
        "2026-11-09",
        "2026-12-08",
        "2026-12-08",
    )
    assert len(body["rows"]) == 30
    assert body["rows"][2] == {
        "alert_date": "2026-12-06",
        "low": 0,
        "nominal": 4,
        "high": 1,
        "total": 5,
    }
    assert [row["total"] for row in body["rows"][:2]] == [9, 0]


@pytest.mark.asyncio
async def test_fire_alerts_list_refuses_a_concession(
    client, auth_override, fake_fire_alerts_list_service
):
    user = await _create_user("fire-alerts-concession")
    auth_override(user.id)

    response = await client.post(
        "/api/fire-alerts/list",
        headers=AUTH,
        json={
            "source": "logging",
            "src_id": "1234",
            "subtype": "logging-concession",
        },
    )

    assert response.status_code == 422
    assert "logging-concession" in response.json()["detail"]
