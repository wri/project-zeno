"""The live VIIRS fire alerts list of an area.

Nothing is written: each request is one analytics pull for one area and
period, and the analytics API caches identical pulls.
"""

import asyncio
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status

from src.agent.datasets.handlers.analytics_handler import AnalyticsHandler
from src.api.auth.dependencies import require_auth
from src.api.schemas import (
    FireAlertsListRequest,
    FireAlertsListResponse,
    UserModel,
)
from src.api.services.alerts_list import (
    InvalidWindowError,
    UnsupportedAreaError,
)
from src.api.services.dashboard_alerts import AlertsUnavailableError
from src.api.services.fire_alerts_list import (
    AnalyticsFireAlertsLatestDate,
    FireAlertsListService,
)
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter()

# As for the integrated alerts list: a dashboard table should not wait as
# long as a chat turn, and the analytics job's cached result makes a retry
# fast.
FIRE_ALERTS_LIST_TIMEOUT_SECONDS = 60
# The upstream message can carry the analytics URL and payload, so the
# client gets this and the log gets the rest.
FIRE_ALERTS_UNAVAILABLE_MESSAGE = (
    "Fire alerts data is unavailable right now. Please try again in a moment."
)


def get_fire_alerts_list_service() -> FireAlertsListService:
    handler = AnalyticsHandler()
    return FireAlertsListService(
        handler, AnalyticsFireAlertsLatestDate(handler.BASE_URL)
    )


def get_today() -> date:
    return date.today()


@router.post("/api/fire-alerts/list", response_model=FireAlertsListResponse)
async def list_fire_alerts(
    body: FireAlertsListRequest,
    user: UserModel = Depends(require_auth),
    service: FireAlertsListService = Depends(get_fire_alerts_list_service),
    today: date = Depends(get_today),
):
    """VIIRS fire alerts in one area, counted per day and confidence level
    (low, nominal and high), newest first.

    The period defaults to the 14 days to the last complete day in the data;
    the newest day is left out while it is still filling up. Admin areas
    (countries, states or provinces, districts) and custom areas only.

    422 for any other area type or an empty period. 502 with a fixed message
    when the analytics API fails or does not answer within 60 seconds.
    """
    aoi = {
        "source": body.source,
        "src_id": body.src_id,
        "subtype": body.subtype,
    }
    request = {
        **aoi,
        "start_date": str(body.start_date),
        "end_date": str(body.end_date),
    }
    try:
        fires = await asyncio.wait_for(
            service.list(aoi, body.start_date, body.end_date, today=today),
            timeout=FIRE_ALERTS_LIST_TIMEOUT_SECONDS,
        )
    except (UnsupportedAreaError, InvalidWindowError) as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        )
    except (AlertsUnavailableError, TimeoutError) as error:
        logger.warning(
            "fire_alerts_list_unavailable", error=repr(error), **request
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=FIRE_ALERTS_UNAVAILABLE_MESSAGE,
        )
    return FireAlertsListResponse.model_validate(fires, from_attributes=True)
