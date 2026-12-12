"""Relative analysis windows, resolved against the analytics API at run time.

A case with ``period: <name>`` asks about a window relative to the data, such
as "the past week" of a dataset that updates daily. Each named period is its
own class; a new one is added where prefetch is wired, not here.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from typing import Any, Protocol

from goldset.groundtruth.catalog import Dataset, dataset_for

LATEST_WEEK = "latest_week"


class PeriodError(Exception):
    """A case's period cannot be resolved."""


class Period(Protocol):
    def window(self, dataset: Dataset) -> tuple[str, str]: ...


class LatestWeek:
    """The 7 days ending on the dataset's latest data date, which the agent
    reads from the same API."""

    def __init__(self, client: Any):
        self.client = client

    def window(self, dataset: Dataset) -> tuple[str, str]:
        endpoint = dataset.endpoint.rsplit("/analytics", 1)[0] + "/latest"
        end = date.fromisoformat(str(self.client.latest(endpoint)["alert_date"]))
        return (end - timedelta(days=6)).isoformat(), end.isoformat()


class PeriodDates:
    """Turns a case's ``period`` into the start and end dates of its request."""

    def __init__(self, periods: dict[str, Period]):
        self.periods = periods

    def apply(self, case: Any) -> Any:
        expected = dict(case.expected or {})
        name = (expected.get("period") or "").strip()
        if not name:
            return case
        period = self.periods.get(name)
        dataset = dataset_for(expected.get("dataset_id") or "")
        if period is None or dataset is None:
            raise PeriodError(
                f"{case.id}: cannot resolve period {name!r} "
                f"(known: {sorted(self.periods)}) for its dataset_id"
            )
        start, end = period.window(dataset)
        return dataclasses.replace(
            case, expected={**expected, "start_date": start, "end_date": end}
        )
