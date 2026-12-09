"""VIIRS fire alerts chart generator."""

from datetime import date
from typing import List, Optional

import pandas as pd

from src.agent.datasets.handlers.analytics_handler import VIIRS_FIRE_ALERTS_ID
from src.agent.subagents.analyst.charts import InsightChart
from src.api.services.charts.base import ChartGenerator
from src.api.services.fire_alerts_counts import count_fire_alerts_by_day

LOW_SERIES = "charts.label.low_confidence"
NOMINAL_SERIES = "charts.label.nominal_confidence"
HIGH_SERIES = "charts.label.high_confidence"
# The series of each ``alert_confidence`` level, from the bottom of a day's
# bar up.
LEVEL_SERIES = {
    "high": HIGH_SERIES,
    "nominal": NOMINAL_SERIES,
    "low": LOW_SERIES,
}
# Provisional until the VIIRS map layer sets its legend colours, which the
# bars should match.
SERIES_COLORS = {
    HIGH_SERIES: "#BD0026",
    NOMINAL_SERIES: "#F03B20",
    LOW_SERIES: "#FD8D3C",
}


class FireAlertsChartGenerator(ChartGenerator):
    """VIIRS fire alerts: detections per day as a stacked bar, one segment
    per confidence level, high on the axis.

    Every day of the period (``for_period``), or without one every day from
    the first fire to the last, gets a row, and a day without detections is
    0 in every level. Unlike integrated alerts, whose quiet days are gaps, a
    day without fires is itself a count: the sensor passes every area daily,
    and the story asks for zero per day.
    """

    dataset_id = VIIRS_FIRE_ALERTS_ID
    label_series = True

    def __init__(self, period: Optional[tuple[date, date]] = None):
        self._period = period

    def for_period(self, start: str, end: str) -> "FireAlertsChartGenerator":
        return FireAlertsChartGenerator(
            (date.fromisoformat(start[:10]), date.fromisoformat(end[:10]))
        )

    def generate(self, rows: List[dict]) -> List[InsightChart]:
        period = self._period or _span_of(rows)
        chart_data = [] if period is None else _daily_series(rows, *period)
        return [
            InsightChart(
                position=0,
                title="charts.fire_alerts.by_confidence",
                chart_type="stacked-bar",
                x_axis="alert_date",
                # Only the axis title: the series fields name the bars.
                y_axis="alert_count",
                series_fields=list(SERIES_COLORS),
                color_map=dict(SERIES_COLORS),
                chart_data=chart_data,
            )
        ]


def _span_of(rows: List[dict]) -> Optional[tuple[date, date]]:
    """Return the first and last day of the rows; None without rows."""
    if not rows:
        return None
    days = pd.to_datetime(
        pd.Series([row.get("alert_date") for row in rows]), format="ISO8601"
    )
    return days.min().date(), days.max().date()


def _daily_series(rows: List[dict], start: date, end: date) -> List[dict]:
    """Build one bar per day, oldest first, with a count per series."""
    counts = (
        count_fire_alerts_by_day(rows, start, end)
        .sort_index()
        .rename(columns=LEVEL_SERIES)[list(SERIES_COLORS)]
    )
    counts.index = [day.isoformat() for day in counts.index]
    return counts.rename_axis("alert_date").reset_index().to_dict("records")
