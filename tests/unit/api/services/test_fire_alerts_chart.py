import pytest

from src.agent.datasets.handlers.analytics_handler import (
    INTEGRATED_ALERTS_ID,
    VIIRS_FIRE_ALERTS_ID,
)
from src.api.services.charts import DETERMINISTIC_GENERATORS
from src.api.services.charts.fire_alerts import (
    HIGH_SERIES,
    LOW_SERIES,
    NOMINAL_SERIES,
    FireAlertsChartGenerator,
)
from src.api.services.charts.views import get_view, view_for_title
from src.api.services.dashboard_alerts import UnexpectedAlertsDataError


def _fires(*days: tuple[str, str, int]) -> list[dict]:
    return [
        {"alert_date": day, "alert_confidence": confidence, "alert_count": n}
        for day, confidence, n in days
    ]


def test_fire_alerts_generator_is_registered_for_viirs():
    generator = FireAlertsChartGenerator()

    assert generator.can_handle(VIIRS_FIRE_ALERTS_ID)
    assert not generator.can_handle(INTEGRATED_ALERTS_ID)
    assert any(
        g.can_handle(VIIRS_FIRE_ALERTS_ID) for g in DETERMINISTIC_GENERATORS
    )


def test_is_a_daily_stacked_bar_of_counts_high_confidence_at_the_bottom():
    (chart,) = FireAlertsChartGenerator().generate([])

    assert chart.chart_type == "stacked-bar"
    assert (chart.x_axis, chart.y_axis) == ("alert_date", "alert_count")
    assert chart.series_fields == [HIGH_SERIES, NOMINAL_SERIES, LOW_SERIES]
    assert set(chart.color_map) == set(chart.series_fields)


def test_sums_each_confidence_level_per_day():
    (chart,) = FireAlertsChartGenerator().generate(
        _fires(
            ("2026-12-06", "nominal", 4),
            ("2026-12-06", "nominal", 3),
            ("2026-12-06T00:00:00", "high", 1),
        )
    )

    assert chart.chart_data == [
        {
            "alert_date": "2026-12-06",
            HIGH_SERIES: 1,
            NOMINAL_SERIES: 7,
            LOW_SERIES: 0,
        }
    ]


def test_every_day_of_the_period_is_zero_without_fires():
    """An area with no fires shows zero per day: the counts are of
    detections, and a day with none detected is a count of 0."""
    generator = FireAlertsChartGenerator().for_period(
        "2026-12-05", "2026-12-07"
    )

    (chart,) = generator.generate(_fires(("2026-12-06", "low", 2)))

    zero = {HIGH_SERIES: 0, NOMINAL_SERIES: 0, LOW_SERIES: 0}
    assert chart.chart_data == [
        {"alert_date": "2026-12-05", **zero},
        {"alert_date": "2026-12-06", **zero, LOW_SERIES: 2},
        {"alert_date": "2026-12-07", **zero},
    ]


def test_days_between_fires_are_zero_without_a_period():
    (chart,) = FireAlertsChartGenerator().generate(
        _fires(("2026-12-07", "high", 3), ("2026-12-05", "low", 2))
    )

    zero = {HIGH_SERIES: 0, NOMINAL_SERIES: 0, LOW_SERIES: 0}
    assert chart.chart_data == [
        {"alert_date": "2026-12-05", **zero, LOW_SERIES: 2},
        {"alert_date": "2026-12-06", **zero},
        {"alert_date": "2026-12-07", **zero, HIGH_SERIES: 3},
    ]


def test_an_unknown_confidence_level_raises():
    with pytest.raises(
        UnexpectedAlertsDataError, match="Unknown fire alert confidence"
    ):
        FireAlertsChartGenerator().generate(
            _fires(("2026-12-06", "highest", 1))
        )


def test_the_chart_is_a_view_the_agent_does_not_show():
    (chart,) = FireAlertsChartGenerator().generate([])

    view = view_for_title(chart.title)
    assert view is get_view("fire_alerts.by_confidence")
    assert view.dataset_id == VIIRS_FIRE_ALERTS_ID
    assert not view.agent_enabled
