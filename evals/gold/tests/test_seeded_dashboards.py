import json

import httpx
import pytest

from goldset.runner.seeded_dashboards import (
    DashboardRemover,
    DashboardSeeder,
    SeedDashboard,
    SeededDashboards,
    remove_run_dashboards,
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

    seeded = SeededDashboards({})
    await DashboardSeeder(client, ALERTS_LAYER).seed([PARA, ACRE], seeded)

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


MATO_GROSSO = SeedDashboard(
    key="mato_grosso",
    name="Mato Grosso",
    aoi={"source": "gadm", "src_id": "BRA.12_1", "subtype": "state-province"},
    alerts_chart=False,
    monitored=False,
)


@pytest.mark.anyio
async def test_a_failed_seed_keeps_the_dashboards_already_made_for_removal():
    def handler(request):
        body = json.loads(request.content) if request.content else {}
        if body.get("name") == "Mato Grosso":
            return httpx.Response(500)
        return httpx.Response(201, json={"id": f"id-{body.get('name')}"})

    client = httpx.AsyncClient(
        base_url="http://zeno", transport=httpx.MockTransport(handler)
    )
    seeded = SeededDashboards({})

    with pytest.raises(httpx.HTTPStatusError):
        await DashboardSeeder(client, ALERTS_LAYER).seed(
            [PARA, MATO_GROSSO, ACRE], seeded
        )

    assert seeded.ids() == {"id-Pará"}


@pytest.mark.anyio
async def test_removal_goes_on_past_a_failed_delete():
    requests = []

    def handler(request):
        requests.append(request.url.path)
        status = 500 if request.url.path.endswith("id-1") else 204
        return httpx.Response(status)

    client = httpx.AsyncClient(
        base_url="http://zeno", transport=httpx.MockTransport(handler)
    )

    await DashboardRemover(client).remove(["id-1", "id-2"])

    assert requests == ["/api/dashboards/id-1", "/api/dashboards/id-2"]


@pytest.mark.anyio
async def test_run_cleanup_removes_trial_dashboards_and_seeds_once_each():
    client, requests = recording_client()
    seeded = SeededDashboards({"para": ("id-1", "Pará")})

    await remove_run_dashboards(
        DashboardRemover(client), seeded, created={"id-1", "id-9"}
    )

    deleted = sorted(r.url.path for r in requests if r.method == "DELETE")
    assert deleted == ["/api/dashboards/id-1", "/api/dashboards/id-9"]
