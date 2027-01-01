"""Tests for the analysis template endpoints.

The analytics pull, the mosaic search and the text model are mocked. The
database writes are real.
"""

from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select

from src.agent.datasets.handlers.base import DataPullResult
from src.agent.imagery import Sentinel2ImageryProvider
from src.agent.imagery.base import ImageryProviderResult
from src.agent.models import ImageryState
from src.api.data_models import (
    DashboardAoiOrm,
    DashboardSectionOrm,
    InsightOrm,
)
from src.api.services.analysis_templates import builder
from src.api.services.analysis_templates.registry import (
    FiresNrtMonitoringArgs,
    ForestLossDriversArgs,
    NrtMonitoringArgs,
    Post2020ForestLossArgs,
)
from src.api.services.charts.tcl import LOSS_COLOR
from src.api.services.charts.tcl_by_driver import DRIVER_COLORS
from src.api.services.dashboard_alerts import AlertsUnavailableError
from tests.api.test_dashboards import AUTH, _create_dashboard, _create_user
from tests.conftest import async_session_maker
from tests.unit.api.analysis_templates.test_builder import _split_pulls

ROWS = {
    "alert_date": ["2026-09-10", "2026-09-12"],
    "alert_confidence": ["high", "low"],
    "area_ha": [3.25, 0.5],
}


def _imagery_ok():
    return ImageryProviderResult(
        status="success",
        message="ok",
        imagery=ImageryState(
            tile_url="https://titiler/mosaic/{z}/{x}/{y}",
            mosaic_id="mosaic-1",
            target_date="2026-09-23",
            aoi_names=["Paraná"],
        ),
    )


@contextmanager
def _sources(
    pull_ok=True, imagery=None, rows=ROWS, pulls=None, permanent=False
):
    """``pulls`` answers each pull by its arguments, in place of ``rows``."""
    pull = DataPullResult(
        success=pull_ok,
        data=rows if pull_ok else None,
        message="" if pull_ok else "analytics API unavailable",
        permanent_failure=permanent,
    )
    with (
        patch.object(
            builder.AnalyticsHandler,
            "pull_data",
            AsyncMock(return_value=pull, side_effect=pulls),
        ),
        # Offline: the alerts list counts from today, as the build does
        # when the analytics API cannot give its latest alert date.
        patch.object(
            builder.AnalyticsAlertsSource,
            "latest_alert_date",
            AsyncMock(side_effect=AlertsUnavailableError("offline")),
        ),
        patch.object(
            builder._IMAGERY_PROVIDER,
            "get_imagery",
            AsyncMock(return_value=imagery or _imagery_ok()),
        ),
        patch.object(
            builder,
            "generate_section_text",
            AsyncMock(
                return_value=("Recent alerts in Paraná", "3.3 ha of alerts.")
            ),
        ),
    ):
        yield


async def _apply(client, dashboard_id, **body):
    return await client.post(
        f"/api/dashboards/{dashboard_id}/sections/from-template",
        headers=AUTH,
        json={"template": "nrt-monitoring", **body},
    )


async def _count(model) -> int:
    async with async_session_maker() as session:
        return await session.scalar(select(func.count()).select_from(model))


# ---------------------------------------------------------------------------
# GET /api/analysis-templates
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_list_templates(client, auth_override):
    user = await _create_user("template-lister")
    auth_override(user.id)

    response = await client.get("/api/analysis-templates", headers=AUTH)

    assert response.status_code == 200
    assert response.json() == [
        {
            "name": "nrt-monitoring",
            "label": "Near-real-time monitoring",
            "args_schema": NrtMonitoringArgs.model_json_schema(),
            "widgets": ["chart", "alerts", "imagery"],
        },
        {
            "name": "fires-nrt-monitoring",
            "label": "Fires near-real-time monitoring",
            "args_schema": FiresNrtMonitoringArgs.model_json_schema(),
            "widgets": ["chart", "fire_alerts", "imagery"],
        },
        {
            "name": "post-2020-forest-loss",
            "label": "Post-2020 forest loss",
            "args_schema": Post2020ForestLossArgs.model_json_schema(),
            "widgets": ["natural_forest_loss", "layer", "imagery"],
        },
        {
            "name": "forest-loss-drivers",
            "label": "Forest loss and its drivers",
            "args_schema": ForestLossDriversArgs.model_json_schema(),
            "widgets": ["chart", "chart", "text", "layer"],
        },
    ]


@pytest.mark.asyncio
async def test_list_templates_requires_auth(client):
    response = await client.get("/api/analysis-templates")
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# POST /api/dashboards/{id}/sections/from-template
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_apply_template_builds_a_section(client, auth_override):
    user = await _create_user("template-owner")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)

    with _sources():
        response = await _apply(client, dashboard["id"])

    assert response.status_code == 201
    body = response.json()
    assert body["warnings"] == []
    assert len(body["widget_ids"]) == 3
    (section,) = body["dashboard"]["sections"]
    assert section["id"] == body["section_id"]
    assert section["title"] == "Recent alerts in Paraná"
    assert section["description"] == "3.3 ha of alerts."
    assert section["template"]["name"] == "nrt-monitoring"
    assert section["template"]["args"] == {}

    widgets = body["dashboard"]["widgets"]
    assert [w["id"] for w in widgets] == body["widget_ids"]
    assert [w["widget_type"] for w in widgets] == [
        "insight",
        "alerts",
        "map",
    ]
    assert all(w["section_id"] == body["section_id"] for w in widgets)
    insight = widgets[0]["insight"]
    assert insight["user_id"] == user.id
    assert insight["is_public"] is False
    assert insight["charts"][0]["x_axis"] == "alert_date"
    assert widgets[1]["config"]["dataset"]["dataset_id"] == 11
    assert widgets[1]["config"]["alerts"] == {
        "aoi": {
            "source": "gadm",
            "src_id": "BRA.16_1",
            "subtype": "state-province",
            "name": "Paraná",
        },
        "days": 30,
    }
    assert widgets[1]["insight"] is None
    assert widgets[2]["config"]["imagery"]["mosaic_id"] == "mosaic-1"


@pytest.mark.asyncio
async def test_apply_post_2020_forest_loss(client, auth_override):
    user = await _create_user("template-post-2020")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)

    with _sources(pulls=_split_pulls()):
        response = await _apply(
            client, dashboard["id"], template="post-2020-forest-loss"
        )

    assert response.status_code == 201
    body = response.json()
    (section,) = body["dashboard"]["sections"]
    assert section["template"]["name"] == "post-2020-forest-loss"
    assert section["template"]["args"] == {}
    assert (
        section["template"]["start_date"],
        section["template"]["end_date"],
    ) == ("2021-01-01", "2025-12-31")
    chart_widget, layer_widget, imagery_widget = body["dashboard"]["widgets"]

    # The series keys are the legend names, and the colours survive the
    # database round trip keyed by them.
    (chart,) = chart_widget["insight"]["charts"]
    assert chart["chart_type"] == "stacked-bar"
    assert chart["series_fields"] == ["Other tree cover", "Natural forest"]
    assert chart["color_map"] == {
        "Natural forest": "#246E24",
        "Other tree cover": "#DC6C9A",
    }
    assert [row["tree_cover_loss_year"] for row in chart["chart_data"]] == [
        2021,
        2022,
        2023,
        2024,
        2025,
    ]
    assert chart_widget["config"] == {}

    assert layer_widget["config"]["size"] == "single"
    dataset = layer_widget["config"]["dataset"]
    assert dataset["context_layer"] == "natural_forest"
    (context,) = dataset["context_layers"]
    assert context["name"] == "natural_forest"
    assert context["tile_url"]
    assert (dataset["start_date"], dataset["end_date"]) == (
        "2021-01-01",
        "2025-12-31",
    )
    assert dataset["tile_url"].endswith("&start_year=2021&end_year=2025")
    assert imagery_widget["config"]["size"] == "single"


@pytest.mark.asyncio
async def test_apply_forest_loss_drivers(client, auth_override):
    """The half-width pie and the text widget survive the database round
    trip."""
    user = await _create_user("template-forest-loss-drivers")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)
    # One answer for both pulls: the loss chart reads the years, the pie
    # the drivers.
    rows = {
        "tree_cover_loss_year": [2001, 2002],
        "tree_cover_loss_driver": ["Logging", "Unknown"],
        "area_ha": [4.0, 1.0],
    }

    with _sources(rows=rows):
        response = await _apply(
            client, dashboard["id"], template="forest-loss-drivers"
        )

    assert response.status_code == 201
    body = response.json()
    (section,) = body["dashboard"]["sections"]
    assert section["template"]["name"] == "forest-loss-drivers"
    assert (
        section["template"]["start_date"],
        section["template"]["end_date"],
    ) == ("2001-01-01", "2025-12-31")
    widgets = body["dashboard"]["widgets"]
    assert [w["widget_type"] for w in widgets] == [
        "insight",
        "insight",
        "text",
        "map",
    ]
    loss, drivers, note, layer = widgets
    # The map layers' chart colours survive the round trip.
    (bars,) = loss["insight"]["charts"]
    assert bars["series_color"] == LOSS_COLOR
    (pie,) = drivers["insight"]["charts"]
    assert pie["chart_type"] == "pie"
    assert pie["color_map"] == {"Logging": DRIVER_COLORS["logging"]}
    assert drivers["config"] == {"size": "single"}
    assert note["config"]["size"] == "single"
    assert "size" not in layer["config"]
    assert layer["config"]["dataset"]["dataset_name"] == (
        "Tree cover loss by dominant driver"
    )
    assert note["config"]["text"].startswith("**How to read this section**")
    # Fixed copy: the frontend captions it as curated, not AI-assisted.
    assert note["config"]["source"] == "template"


@pytest.mark.asyncio
async def test_post_2020_forest_loss_without_imagery_for_a_large_area(
    client, auth_override
):
    """The real Sentinel-2 provider refuses an area over its size limit; the
    section is then built without the imagery."""
    user = await _create_user("template-post-2020-large")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)

    with (
        _sources(pulls=_split_pulls()),
        # Undo the mock of _sources, so the provider's area check runs.
        patch.object(
            builder._IMAGERY_PROVIDER,
            "get_imagery",
            Sentinel2ImageryProvider().get_imagery,
        ),
        # Paraná's bbox: about 311,000 km².
        patch.object(
            builder,
            "fetch_aoi_bbox_or_none",
            AsyncMock(return_value=[-54.6, -26.7, -48.0, -22.5]),
        ),
    ):
        response = await _apply(
            client, dashboard["id"], template="post-2020-forest-loss"
        )

    assert response.status_code == 201
    body = response.json()
    (warning,) = body["warnings"]
    assert "50\u202f000 km²" in warning
    assert [w["widget_type"] for w in body["dashboard"]["widgets"]] == [
        "insight",
        "map",
    ]


@pytest.mark.asyncio
async def test_apply_template_goes_after_the_last_section(
    client, auth_override
):
    user = await _create_user("template-after")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)
    await client.post(
        f"/api/dashboards/{dashboard['id']}/sections",
        headers=AUTH,
        json={"title": "Mine"},
    )

    with _sources():
        body = (await _apply(client, dashboard["id"])).json()

    sections = body["dashboard"]["sections"]
    assert [s["title"] for s in sections] == [
        "Mine",
        "Recent alerts in Paraná",
    ]
    assert sections[1]["position"] == 1
    assert sections[1]["template"]["args"] == {}


@pytest.mark.asyncio
async def test_missing_imagery_is_a_warning(client, auth_override):
    user = await _create_user("template-no-imagery")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)
    no_imagery = ImageryProviderResult(
        status="error", message="No cloud-free imagery in the period."
    )

    with _sources(imagery=no_imagery):
        response = await _apply(client, dashboard["id"])

    assert response.status_code == 201
    body = response.json()
    assert body["warnings"] == ["No cloud-free imagery in the period."]
    assert len(body["widget_ids"]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"template": "no-such-template"},
        # nrt-monitoring always covers the 30 days to the latest alert date.
        {"template": "nrt-monitoring", "args": {"days": 7}},
        {"template": "nrt-monitoring", "args": {"window": 7}},
        {"template": "post-2020-forest-loss", "args": {"days": 30}},
    ],
)
async def test_invalid_request_is_422(client, auth_override, body):
    user = await _create_user("template-422")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)

    response = await client.post(
        f"/api/dashboards/{dashboard['id']}/sections/from-template",
        headers=AUTH,
        json=body,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_dashboard_without_area_is_422(client, auth_override):
    user = await _create_user("template-no-area")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)
    async with async_session_maker() as session:
        await session.execute(delete(DashboardAoiOrm))
        await session.commit()

    with _sources():
        response = await _apply(client, dashboard["id"])

    assert response.status_code == 422
    assert "no area" in response.json()["detail"]


@pytest.mark.asyncio
async def test_not_the_owner_is_404(client, auth_override):
    owner = await _create_user("template-real-owner")
    other = await _create_user("template-other")
    auth_override(owner.id)
    dashboard = await _create_dashboard(client)

    auth_override(other.id)
    with _sources():
        response = await _apply(client, dashboard["id"])

    assert response.status_code == 404
    assert await _count(DashboardSectionOrm) == 0


@pytest.mark.asyncio
async def test_failed_pull_is_502_and_writes_nothing(client, auth_override):
    user = await _create_user("template-502")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)

    with _sources(pull_ok=False):
        response = await _apply(client, dashboard["id"])

    assert response.status_code == 502
    assert "analytics API unavailable" in response.json()["detail"]
    assert await _count(DashboardSectionOrm) == 0
    assert await _count(InsightOrm) == 0


@pytest.mark.asyncio
async def test_unusable_area_is_422_and_writes_nothing(client, auth_override):
    """An area too small to analyse fails the same way on every retry, so it
    is the caller's input to change, not a gateway fault to retry."""
    user = await _create_user("template-422-area")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)

    with _sources(pull_ok=False, permanent=True):
        response = await _apply(client, dashboard["id"])

    assert response.status_code == 422
    assert "analytics API unavailable" in response.json()["detail"]
    assert await _count(DashboardSectionOrm) == 0
    assert await _count(InsightOrm) == 0


@pytest.mark.asyncio
async def test_public_dashboard_gets_public_insights(client, auth_override):
    user = await _create_user("template-public")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)
    await client.patch(
        f"/api/dashboards/{dashboard['id']}/public",
        headers=AUTH,
        json={"is_public": True},
    )

    with _sources():
        body = (await _apply(client, dashboard["id"])).json()

    assert body["dashboard"]["widgets"][0]["insight"]["is_public"] is True


@pytest.mark.asyncio
async def test_template_section_is_editable(client, auth_override):
    user = await _create_user("template-edit")
    auth_override(user.id)
    dashboard = await _create_dashboard(client)
    with _sources():
        body = (await _apply(client, dashboard["id"])).json()
    section_id = body["section_id"]
    base = f"/api/dashboards/{dashboard['id']}"

    renamed = await client.patch(
        f"{base}/sections/{section_id}",
        headers=AUTH,
        json={"title": "My title"},
    )
    assert renamed.status_code == 200
    (section,) = renamed.json()["sections"]
    assert section["title"] == "My title"
    # The provenance record stays after an edit.
    assert section["template"]["name"] == "nrt-monitoring"

    moved = await client.patch(
        f"{base}/widgets/{body['widget_ids'][2]}",
        headers=AUTH,
        json={"section_id": None},
    )
    assert moved.status_code == 200
    imagery = next(
        w for w in moved.json()["widgets"] if w["id"] == body["widget_ids"][2]
    )
    assert imagery["section_id"] is None

    deleted = await client.delete(
        f"{base}/sections/{section_id}", headers=AUTH
    )
    assert deleted.status_code == 204
    after = (await client.get(base, headers=AUTH)).json()
    assert after["sections"] == []
    assert len(after["widgets"]) == 3
    assert all(w["section_id"] is None for w in after["widgets"])
    assert await _count(InsightOrm) == 1


# The build counts back from today: a day inside its 14-day period.
FIRE_DAY = (date.today() - timedelta(days=3)).isoformat()
FIRE_ROWS = {
    "alert_date": [FIRE_DAY, FIRE_DAY],
    "alert_confidence": ["nominal", "high"],
    "alert_count": [4, 1],
}
CUSTOM_AREA = {
    "source": "custom",
    "src_id": "9f1c2b7e-0000-4000-8000-000000000001",
    "subtype": "custom-area",
    "name": "My forest",
}
PROTECTED_AREA = {
    "source": "wdpa",
    "src_id": "555625448",
    "subtype": "protected-area",
    "name": "My park",
}


@pytest.mark.parametrize(
    "aoi",
    [None, CUSTOM_AREA, PROTECTED_AREA],
    ids=["admin", "custom", "protected"],
)
@pytest.mark.asyncio
async def test_apply_fires_nrt_monitoring(client, auth_override, aoi):
    user = await _create_user(
        f"fires-owner-{aoi['subtype'] if aoi else 'admin'}"
    )
    auth_override(user.id)
    dashboard = await _create_dashboard(client, aois=[aoi] if aoi else None)

    with (
        _sources(rows=FIRE_ROWS),
        patch.object(
            builder.AnalyticsFireAlertsLatestDate,
            "latest_alert_date",
            AsyncMock(return_value=date.today()),
        ),
    ):
        response = await _apply(
            client, dashboard["id"], template="fires-nrt-monitoring"
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["warnings"] == []
    widgets = body["dashboard"]["widgets"]
    assert [w["widget_type"] for w in widgets] == [
        "insight",
        "fire_alerts",
        "map",
    ]
    chart = widgets[0]["insight"]["charts"][0]
    # 30 days, every one with a count, 0 on the days without fires.
    assert len(chart["chart_data"]) == 30
    assert widgets[1]["config"]["dataset"]["dataset_id"] == 13
    assert widgets[1]["config"]["alerts"]["days"] == 30
