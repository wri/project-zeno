import json

import httpx
import pytest

from goldset.runner.seeded_dashboards import (
    DashboardSeeder,
    SeedDashboard,
    SeededDashboards,
)

ALERTS_LAYER = {"dataset_id": 11, "tile_url": "https://tiles/alerts/{z}/{x}/{y}.png"}
PARA = SeedDashboard(
    key="para",
    name="Pará",
    aoi={"source": "gadm", "src_id": "BRA.14_1", "subtype": "state-province"},
    alerts_chart=True,
    monitored=True,
)
ACRE = SeedDashboard(
    key="acre",
    name="Acre",
    aoi={"source": "gadm", "src_id": "BRA.1_1", "subtype": "state-province"},
    alerts_chart=False,
    monitored=False,
)


def recording_client():
    requests = []

    def handler(request):
        requests.append(request)
        body = json.loads(request.content) if request.content else {}
        if request.url.path == "/api/dashboards":
            return httpx.Response(201, json={"id": f"id-{body['name']}"})
        return httpx.Response(201, json={})

    client = httpx.AsyncClient(
        base_url="http://zeno", transport=httpx.MockTransport(handler)
    )
    return client, requests


@pytest.mark.anyio
async def test_seeds_each_dashboard_with_its_alerts_chart_and_monitoring():
    client, requests = recording_client()

    seeded = await DashboardSeeder(client, ALERTS_LAYER).seed([PARA, ACRE])

    calls = [(r.method, r.url.path) for r in requests]
    assert calls == [
        ("POST", "/api/dashboards"),
        ("POST", "/api/dashboards/id-Pará/widgets"),
        ("PUT", "/api/dashboards/id-Pará/subscriptions"),
        ("POST", "/api/dashboards"),
    ]
    assert json.loads(requests[1].content)["config"] == {"dataset": ALERTS_LAYER}
    assert seeded.view_context({"page": "dashboard", "dashboard": "para"}) == {
        "page": "dashboard",
        "dashboard_id": "id-Pará",
        "dashboard_name": "Pará",
    }


def test_a_view_context_naming_no_seeded_dashboard_is_an_error():
    seeded = SeededDashboards({})

    with pytest.raises(KeyError):
        seeded.view_context({"page": "dashboard", "dashboard": "para"})


@pytest.mark.anyio
async def test_removes_every_seeded_dashboard():
    client, requests = recording_client()
    seeded = SeededDashboards({"para": ("id-1", "Pará"), "acre": ("id-2", "Acre")})

    await DashboardSeeder(client, ALERTS_LAYER).remove(seeded)

    assert [(r.method, r.url.path) for r in requests] == [
        ("DELETE", "/api/dashboards/id-1"),
        ("DELETE", "/api/dashboards/id-2"),
    ]
