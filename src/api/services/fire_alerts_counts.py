"""Daily VIIRS fire alert counts by confidence level."""

from datetime import date
from typing import Optional

import pandas as pd

from src.agent.datasets.handlers.analytics_handler import (
    VIIRS_FIRE_ALERTS_CONFIDENCES,
)
from src.api.services.dashboard_alerts import UnexpectedAlertsDataError

FIRE_ALERT_COLUMNS = ("alert_date", "alert_confidence", "alert_count")


def count_fire_alerts_by_day(
    data: Optional[dict | list[dict]], start: date, end: date
) -> pd.DataFrame:
    """Count fire alerts per day and confidence level, one row for every
    day from ``start`` to ``end``, newest first. ``data`` is the analytics
    result's columns or a list of its rows. Raises
    ``UnexpectedAlertsDataError`` for a result it cannot read."""
    days = pd.date_range(start, end, freq="D")[::-1].date
    try:
        alerts = pd.DataFrame(data)
    except (TypeError, ValueError) as error:
        raise UnexpectedAlertsDataError(
            f"Unexpected fire alerts result: {error}"
        ) from error
    if alerts.empty:
        alerts = pd.DataFrame(columns=list(FIRE_ALERT_COLUMNS))
    else:
        if missing := [n for n in FIRE_ALERT_COLUMNS if n not in alerts]:
            raise UnexpectedAlertsDataError(
                f"The fire alerts result has no {', '.join(missing)} column."
            )
        try:
            alerts["alert_date"] = pd.to_datetime(
                alerts["alert_date"], format="ISO8601"
            ).dt.date
            alerts["alert_count"] = pd.to_numeric(alerts["alert_count"])
        except (TypeError, ValueError) as error:
            raise UnexpectedAlertsDataError(
                f"Unexpected fire alerts result: {error}"
            ) from error
        if alerts["alert_count"].isna().any():
            raise UnexpectedAlertsDataError(
                "The fire alerts result has a missing alert_count."
            )
        known = set(VIIRS_FIRE_ALERTS_CONFIDENCES)
        if unknown := set(alerts["alert_confidence"]) - known:
            raise UnexpectedAlertsDataError(
                f"Unknown fire alert confidence: {unknown}"
            )
    counts = alerts.pivot_table(
        index="alert_date",
        columns="alert_confidence",
        values="alert_count",
        aggfunc="sum",
    )
    return (
        counts.reindex(index=days, columns=VIIRS_FIRE_ALERTS_CONFIDENCES)
        .fillna(0)
        .astype(int)
    )
