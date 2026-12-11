"""Relative analysis windows, resolved against the analytics API at run time.

A case with ``period: latest_week`` asks about "the past week" of a dataset
that updates daily. The window is the 7 days ending on the dataset's latest
data date, which the agent reads from the same API.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from typing import Any

from goldset.groundtruth.catalog import dataset_for

LATEST_WEEK = "latest_week"


class PeriodError(Exception):
    """A case's period cannot be resolved."""


def latest_week(latest_date: str) -> tuple[str, str]:
    end = date.fromisoformat(latest_date)
    return (end - timedelta(days=6)).isoformat(), end.isoformat()


def latest_endpoint(analytics_endpoint: str) -> str:
    """The dataset's latest-data endpoint, next to its analytics endpoint."""
    return analytics_endpoint.rsplit("/analytics", 1)[0] + "/latest"


def with_period(case: Any, client: Any) -> Any:
    """The case with its ``period`` turned into start and end dates."""
    expected = dict(getattr(case, "expected", {}) or {})
    period = (expected.get("period") or "").strip()
    if not period:
        return case
    if period != LATEST_WEEK:
        raise PeriodError(f"{case.id}: unknown period {period!r}")
    dataset = dataset_for(expected.get("dataset_id") or "")
    if dataset is None:
        raise PeriodError(f"{case.id}: period needs a known dataset_id")
    latest = client.latest(latest_endpoint(dataset.endpoint))
    start, end = latest_week(str(latest["alert_date"]))
    return dataclasses.replace(
        case, expected={**expected, "start_date": start, "end_date": end}
    )
