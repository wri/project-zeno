from datetime import date

import pytest

from src.agent.datasets.handlers.analytics_handler import VIIRS_FIRE_ALERTS_ID
from src.api.services.alerts_list import (
    InvalidWindowError,
    UnsupportedAreaError,
)
from src.api.services.dashboard_alerts import (
    AlertsUnavailableError,
    UnexpectedAlertsDataError,
)
from src.api.services.fire_alerts_list import (
    FireAlertsDay,
    FireAlertsListService,
)
from tests.unit.api.services.test_alerts_list import FakeHandler, FakeLatest

TODAY = date(2026, 12, 9)
# The newest day in the data, still filling up until the next daily run.
NEWEST = date(2026, 12, 8)
LAST_COMPLETE = date(2026, 12, 7)
DISTRICT = {
    "source": "gadm",
    "src_id": "BRA.16.137_2",
    "subtype": "district-county",
}


def _rows(*rows):
    """Column-oriented analytics data from (date, confidence, count) rows."""
    return {
        "aoi_id": ["BRA.16.137"] * len(rows),
        "aoi_type": ["admin"] * len(rows),
        "alert_date": [row[0] for row in rows],
        "alert_confidence": [row[1] for row in rows],
        "alert_count": [row[2] for row in rows],
    }


async def _list(handler=None, aoi=DISTRICT, latest=None, **kwargs):
    service = FireAlertsListService(
        handler or FakeHandler(_rows()), latest or FakeLatest(NEWEST)
    )
    return await service.list(dict(aoi), today=TODAY, **kwargs)


@pytest.mark.asyncio
async def test_defaults_to_the_14_days_to_the_last_complete_day():
    handler = FakeHandler(_rows())

    fires = await _list(handler)

    assert (fires.start_date, fires.end_date) == (
        date(2026, 11, 24),
        LAST_COMPLETE,
    )
    assert fires.latest_alert_date == LAST_COMPLETE
    (call,) = handler.calls
    assert (call["start_date"], call["end_date"]) == (
        "2026-11-24",
        "2026-12-07",
    )


@pytest.mark.asyncio
async def test_every_day_has_a_row_with_each_confidence_level():
    handler = FakeHandler(
        _rows(
            ("2026-12-07", "nominal", 5),
            ("2026-12-07", "nominal", 2),
            ("2026-12-07", "high", 1),
            ("2026-12-05", "low", 3),
        )
    )

    fires = await _list(handler, start=date(2026, 12, 4))

    assert fires.rows == [
        FireAlertsDay(date(2026, 12, 7), low=0, nominal=7, high=1),
        FireAlertsDay(date(2026, 12, 6), low=0, nominal=0, high=0),
        FireAlertsDay(date(2026, 12, 5), low=3, nominal=0, high=0),
        FireAlertsDay(date(2026, 12, 4), low=0, nominal=0, high=0),
    ]
    assert fires.rows[0].total == 8


@pytest.mark.asyncio
async def test_the_newest_partial_day_is_never_listed():
    handler = FakeHandler(_rows())

    fires = await _list(handler, end=TODAY)

    assert fires.end_date == LAST_COMPLETE
    assert handler.calls[0]["end_date"] == "2026-12-07"


@pytest.mark.asyncio
async def test_the_start_is_clamped_to_the_year_the_data_keeps():
    handler = FakeHandler(_rows())

    fires = await _list(handler, start=date(2025, 1, 1))

    # The data holds the 365 days to its newest day.
    assert fires.start_date == date(2025, 12, 9)
    assert handler.calls[0]["start_date"] == "2025-12-09"


@pytest.mark.asyncio
async def test_without_a_latest_alert_date_the_list_is_unavailable():
    """Guessing the end would fill days the data may not reach with zeros."""
    handler = FakeHandler(_rows())
    unreadable = FakeLatest(error=AlertsUnavailableError("No latest date"))

    with pytest.raises(AlertsUnavailableError):
        await _list(handler, latest=unreadable)
    assert handler.calls == []


@pytest.mark.asyncio
async def test_data_to_is_the_latest_day_with_alerts():
    handler = FakeHandler(
        _rows(("2026-12-03", "low", 1), ("2026-12-05", "low", 0))
    )

    fires = await _list(handler)

    assert fires.data_to == date(2026, 12, 3)


@pytest.mark.asyncio
async def test_an_area_without_fires_has_no_data_date_and_zero_rows():
    fires = await _list()

    assert fires.data_to is None
    assert len(fires.rows) == 14
    assert all(row.total == 0 for row in fires.rows)


@pytest.mark.asyncio
async def test_pulls_viirs_fire_alerts_once_for_a_copy_of_the_area():
    handler = FakeHandler(_rows())
    aoi = dict(DISTRICT)

    await FireAlertsListService(handler, FakeLatest(NEWEST)).list(
        aoi, today=TODAY
    )

    (call,) = handler.calls
    assert call["dataset"] == {
        "dataset_id": VIIRS_FIRE_ALERTS_ID,
        "parameters": None,
    }
    assert call["aois"] == [DISTRICT]
    assert aoi == DISTRICT


@pytest.mark.parametrize(
    "aoi",
    [
        {"source": "gadm", "src_id": "BRA", "subtype": "country"},
        {"source": "gadm", "src_id": "BRA.16_1", "subtype": "state-province"},
        {"source": "custom", "src_id": "a1b2", "subtype": "custom-area"},
    ],
)
@pytest.mark.asyncio
async def test_admin_and_custom_areas_are_listed(aoi):
    handler = FakeHandler(_rows())

    await _list(handler, aoi=aoi)

    assert len(handler.calls) == 1


@pytest.mark.parametrize(
    "subtype",
    [
        "protected-area",
        "key-biodiversity-area",
        "indigenous-and-community-land",
        "municipality",
        "logging-concession",
    ],
)
@pytest.mark.asyncio
async def test_an_unsupported_area_never_reaches_the_api(subtype):
    handler = FakeHandler(_rows())

    with pytest.raises(UnsupportedAreaError):
        await _list(handler, aoi={**DISTRICT, "subtype": subtype})

    assert handler.calls == []


@pytest.mark.asyncio
async def test_an_empty_period_never_reaches_the_api():
    handler = FakeHandler(_rows())

    with pytest.raises(InvalidWindowError):
        await _list(handler, start=TODAY)

    assert handler.calls == []


@pytest.mark.asyncio
async def test_a_failed_pull_raises_with_the_upstream_message():
    handler = FakeHandler(success=False, message="upstream failed")

    with pytest.raises(AlertsUnavailableError, match="upstream failed"):
        await _list(handler)


@pytest.mark.asyncio
async def test_an_unknown_confidence_level_is_unexpected_data():
    handler = FakeHandler(_rows(("2026-12-07", "highest", 1)))

    with pytest.raises(UnexpectedAlertsDataError):
        await _list(handler)


@pytest.mark.asyncio
async def test_a_missing_count_is_unexpected_data_not_zero():
    handler = FakeHandler(_rows(("2026-12-07", "high", None)))

    with pytest.raises(UnexpectedAlertsDataError, match="alert_count"):
        await _list(handler)
