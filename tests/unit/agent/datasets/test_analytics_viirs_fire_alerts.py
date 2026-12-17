"""The analytics request for VIIRS fire alerts. The endpoint counts only high
confidence detections unless asked for others, and high confidence is about
4% of all detections."""

from unittest.mock import AsyncMock, patch

import pytest

from src.agent.datasets.handlers.analytics_handler import (
    VIIRS_FIRE_ALERTS_ID,
    AnalyticsHandler,
)

VIIRS_FIRE_ALERTS = {"dataset_id": VIIRS_FIRE_ALERTS_ID}
DISTRICT = {"src_id": "BRA.16.137_2", "subtype": "district-county"}


def test_the_handler_takes_viirs_fire_alerts():
    assert AnalyticsHandler().can_handle(VIIRS_FIRE_ALERTS)


@pytest.mark.asyncio
async def test_the_request_asks_for_every_confidence_level():
    payload = await AnalyticsHandler()._build_payload(
        VIIRS_FIRE_ALERTS, [dict(DISTRICT)], "2026-11-24", "2026-12-07"
    )

    assert payload == {
        "aoi": {"type": "admin", "ids": ["BRA.16.137"]},
        "start_date": "2026-11-24",
        "end_date": "2026-12-07",
        "alert_confidence": ["low", "nominal", "high"],
    }


def test_custom_areas_are_sent_as_their_geometry():
    aoi = {"subtype": "custom-area", "source": "custom"}

    assert AnalyticsHandler()._get_aoi_type(aoi, VIIRS_FIRE_ALERTS) == {
        "type": "feature_collection"
    }


class _Response:
    status_code = 200
    text = ""
    headers: dict = {}

    def json(self):
        return {"status": "success", "data": {}}


@pytest.mark.asyncio
async def test_a_pull_goes_to_the_viirs_fire_alerts_endpoint():
    handler = AnalyticsHandler()
    request = AsyncMock(return_value=_Response())
    with (
        patch.object(handler, "_request_analysis", request),
        patch.object(
            handler,
            "_process_response_data",
            AsyncMock(return_value=({"x": [1]}, 1, "ok", "https://a/b")),
        ),
    ):
        result = await handler.pull_data(
            query="",
            dataset=VIIRS_FIRE_ALERTS,
            start_date="2026-11-24",
            end_date="2026-12-07",
            change_over_time_query=False,
            aois=[dict(DISTRICT, source="gadm")],
        )

    assert result.success, result.message
    endpoint_url = request.call_args.args[0]
    assert endpoint_url.endswith("/v0/land_change/viirs_fire_alerts/analytics")
