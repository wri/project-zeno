import json
from uuid import UUID

from src.api.services.monitored_dashboards import (
    MonitoredDashboard,
    MonitoredDashboards,
)

PARANA_ID = UUID("00000000-0000-0000-0000-000000000001")
GARDEN_ID = UUID("00000000-0000-0000-0000-000000000002")
CONCESSION_ID = UUID("00000000-0000-0000-0000-000000000003")


class FakeRepository:
    def __init__(self, dashboards):
        self.dashboards = dashboards
        self.users = []

    async def list_for_user(self, user_id):
        self.users.append(user_id)
        return self.dashboards

    async def get_for_user(self, user_id, dashboard_id):
        self.users.append(user_id)
        for dashboard in self.dashboards:
            if str(dashboard.id) == dashboard_id:
                return dashboard
        return None


async def test_lists_each_dashboard_with_its_monitoring_and_analytics_area():
    repository = FakeRepository(
        [
            MonitoredDashboard(
                id=PARANA_ID,
                name="Paraná",
                aoi={
                    "source": "gadm",
                    "src_id": "BRA.16_1",
                    "subtype": "state-province",
                    "name": "Paraná, Brazil",
                },
                monitored_datasets=("integrated_alerts",),
                can_be_monitored=True,
            ),
            MonitoredDashboard(
                id=GARDEN_ID,
                name="My garden",
                aoi={
                    "source": "custom",
                    "src_id": "a1b2",
                    "subtype": "custom-area",
                    "name": "My garden",
                },
                monitored_datasets=(),
                can_be_monitored=False,
            ),
        ]
    )

    reply = json.loads(await MonitoredDashboards(repository).list("user-1"))

    assert repository.users == ["user-1"]
    assert reply["dashboards"] == [
        {
            "id": str(PARANA_ID),
            "link": f"/dashboards/{PARANA_ID}",
            "name": "Paraná",
            "area_name": "Paraná, Brazil",
            "aoi": {"type": "admin", "ids": ["BRA.16"]},
            "monitored_datasets": ["integrated_alerts"],
            "can_be_monitored": True,
        },
        {
            "id": str(GARDEN_ID),
            "link": f"/dashboards/{GARDEN_ID}",
            "name": "My garden",
            "area_name": "My garden",
            "aoi": {"type": "custom_aoi", "ids": ["a1b2"]},
            "monitored_datasets": [],
            "can_be_monitored": False,
        },
    ]


async def test_an_area_the_analytics_api_cannot_name_has_no_aoi():
    repository = FakeRepository(
        [
            MonitoredDashboard(
                id=CONCESSION_ID,
                name="Concession",
                aoi={
                    "source": "logging",
                    "src_id": "cmr-123",
                    "subtype": "logging",
                    "name": "Concession 123",
                },
                monitored_datasets=(),
                can_be_monitored=True,
            )
        ]
    )

    reply = json.loads(await MonitoredDashboards(repository).list("user-1"))

    assert reply["dashboards"][0]["aoi"] is None


async def test_a_user_without_dashboards_is_told_so():
    reply = await MonitoredDashboards(FakeRepository([])).list("user-1")

    assert reply == "The user has no dashboards."


PARANA = MonitoredDashboard(
    id=PARANA_ID,
    name="Paraná",
    aoi={
        "source": "gadm",
        "src_id": "BRA.16_1",
        "subtype": "state-province",
        "name": "Paraná, Brazil",
    },
    monitored_datasets=("integrated_alerts",),
    can_be_monitored=True,
)


async def test_gets_one_dashboard_in_the_same_form_as_the_list():
    service = MonitoredDashboards(FakeRepository([PARANA]))

    one = json.loads(await service.get("user-1", str(PARANA_ID)))
    listed = json.loads(await service.list("user-1"))

    assert one == listed["dashboards"][0]


async def test_a_dashboard_the_user_cannot_see_is_not_found():
    service = MonitoredDashboards(FakeRepository([PARANA]))

    assert await service.get("user-1", str(GARDEN_ID)) == (
        "Dashboard not found."
    )
