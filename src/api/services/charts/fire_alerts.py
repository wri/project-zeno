"""VIIRS fire alerts chart generator."""

from datetime import date, timedelta
from typing import List, Optional

from src.agent.datasets.handlers.analytics_handler import VIIRS_FIRE_ALERTS_ID
from src.agent.subagents.analyst.charts import InsightChart
from src.api.services.charts.base import ChartGenerator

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

    Every day of the period (``for_period``) gets a row, and a day without
    detections is 0 in every level. Unlike integrated alerts, whose quiet
    days are gaps, a day without fires is itself a count: the sensor passes
    every area daily, and the story asks for zero per day.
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
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            level = row.get("alert_confidence")
            if level not in LEVEL_SERIES:
                raise ValueError(f"Unknown fire alert confidence: {level!r}")
            day = str(row.get("alert_date", ""))[:10]
            levels = counts.setdefault(day, dict.fromkeys(SERIES_COLORS, 0))
            levels[LEVEL_SERIES[level]] += int(row.get("alert_count") or 0)

        if self._period is not None:
            start, end = self._period
            for offset in range((end - start).days + 1):
                day = (start + timedelta(days=offset)).isoformat()
                counts.setdefault(day, dict.fromkeys(SERIES_COLORS, 0))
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
                chart_data=[
                    {"alert_date": day, **counts[day]}
                    for day in sorted(counts)
                ],
            )
        ]
