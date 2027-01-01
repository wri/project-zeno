"""The analytics API fails a job for an area that holds no pixel centre, and
hands the failed job back on every retry. The pull must tell that failure,
which no retry fixes, from one that may pass."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.agent.datasets.handlers import analytics_handler
from src.agent.datasets.handlers.analytics_handler import AnalyticsHandler

LINK = "http://analytics/tree_cover_loss/analytics/5e095ba0"
AOI = {
    "name": "Llanos near Arauca",
    "subtype": "custom-area",
    "source": "custom",
    "src_id": "b89bcc67-fcbd-4cf8-8d08-38efdcba0cd2",
}
DATASET = {
    "dataset_id": 4,
    "dataset_name": "Tree cover loss",
    "analytics_api_endpoint": "/v0/land_change/tree_cover_loss/analytics",
}


def _client(job_message=None, status_code=200):
    """An httpx client whose GET answers with the job's own state."""

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        async def get(self, url, headers=None):
            return httpx.Response(
                status_code,
                json={
                    "status": "success",
                    "data": {"status": "failed", "message": job_message},
                },
            )

    return FakeClient


async def _pull(post_status, job_message=None, get_status=200):
    handler = AnalyticsHandler()
    post = httpx.Response(
        202, json={"status": post_status, "data": {"link": LINK}}
    )
    with (
        patch.object(handler, "_build_payload", AsyncMock(return_value={})),
        patch.object(
            handler, "_request_analysis", AsyncMock(return_value=post)
        ),
        patch.object(
            analytics_handler.httpx,
            "AsyncClient",
            _client(job_message, get_status),
        ),
    ):
        return await handler.pull_data(
            "q", DATASET, "2021-01-01", "2025-12-31", False, [AOI]
        )


@pytest.mark.asyncio
async def test_a_failed_job_for_a_too_small_area_is_permanent():
    result = await _pull(
        "failed", "AOI is too small. Please select a larger AOI "
    )

    assert not result.success
    assert result.permanent_failure
    assert "AOI is too small" in result.message
    assert result.analytics_api_url == LINK


@pytest.mark.asyncio
async def test_a_failed_job_with_another_reason_is_not_permanent():
    result = await _pull("failed", "Some worker crashed")

    assert not result.success
    assert not result.permanent_failure
    assert "Some worker crashed" in result.message


@pytest.mark.asyncio
async def test_a_failed_job_whose_reason_cannot_be_read_is_not_permanent():
    result = await _pull("failed", get_status=500)

    assert not result.success
    assert not result.permanent_failure


@pytest.mark.asyncio
async def test_a_job_that_fails_while_polled_for_a_too_small_area_is_permanent():
    result = await _pull(
        "pending", "AOI is too small. Please select a larger AOI "
    )

    assert not result.success
    assert result.permanent_failure
