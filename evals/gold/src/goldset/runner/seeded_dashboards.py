"""Dashboards created for the run's user before any trial, for cases about
the user's own dashboards (``fixtures/seeded_dashboards.yaml``).

Each run creates them through the agent API and deletes them when it ends,
so a case's expected figures never depend on what an earlier run left
behind. A case refers to one by its key, in its ``view_context``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml


@dataclass(frozen=True)
class SeedDashboard:
    key: str
    name: str
    # The dashboard's area as the agent API stores it: source, src_id,
    # subtype and name.
    aoi: dict[str, str]
    # An integrated alerts map, which makes the dashboard eligible for alerts.
    alerts_chart: bool
    # Alert emails turned on; needs the alerts chart.
    monitored: bool


@dataclass(frozen=True)
class SeedFile:
    alerts_layer: dict[str, Any]
    dashboards: list[SeedDashboard]


def read_seed_file(path: Path) -> SeedFile:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    dashboards = []
    for key, spec in raw["dashboards"].items():
        dashboard = SeedDashboard(
            key=key,
            name=spec["name"],
            aoi=spec["aoi"],
            alerts_chart=bool(spec.get("alerts_chart")),
            monitored=bool(spec.get("monitored")),
        )
        if dashboard.monitored and not dashboard.alerts_chart:
            raise ValueError(f"{path}: {key} is monitored without an alerts chart")
        dashboards.append(dashboard)
    return SeedFile(alerts_layer=raw["alerts_layer"], dashboards=dashboards)


class SeededDashboards:
    """The seeded dashboards' ids and names, by key."""

    def __init__(self, dashboards: dict[str, tuple[str, str]]):
        self.dashboards = dashboards

    def ids(self) -> set[str]:
        return {dashboard_id for dashboard_id, _name in self.dashboards.values()}

    def view_context(self, case_view_context: dict[str, str]) -> dict[str, str]:
        """A case's view context as the agent API takes it: a ``dashboard`` key
        becomes that seeded dashboard's id and name."""
        context = dict(case_view_context)
        key = context.pop("dashboard", None)
        if key is None:
            return context
        dashboard_id, name = self.dashboards[key]
        return {**context, "dashboard_id": dashboard_id, "dashboard_name": name}


class DashboardSeeder:
    def __init__(self, client: httpx.AsyncClient, alerts_layer: dict[str, Any]):
        self.client = client
        self.alerts_layer = alerts_layer

    async def seed(
        self, dashboards: list[SeedDashboard], seeded: SeededDashboards
    ) -> None:
        """Adds each dashboard to ``seeded`` as soon as it exists, so a failure
        part way still leaves the earlier ones to remove."""
        for dashboard in dashboards:
            dashboard_id = await self.create(dashboard)
            seeded.dashboards[dashboard.key] = (dashboard_id, dashboard.name)

    async def create(self, dashboard: SeedDashboard) -> str:
        response = await self.client.post(
            "/api/dashboards",
            json={"name": dashboard.name, "aois": [dashboard.aoi]},
        )
        response.raise_for_status()
        dashboard_id = response.json()["id"]
        if dashboard.alerts_chart:
            response = await self.client.post(
                f"/api/dashboards/{dashboard_id}/widgets",
                json={"widget_type": "map", "config": {"dataset": self.alerts_layer}},
            )
            response.raise_for_status()
        if dashboard.monitored:
            response = await self.client.put(
                f"/api/dashboards/{dashboard_id}/subscriptions",
                json={"datasets": ["integrated_alerts"], "channels": ["email"]},
            )
            response.raise_for_status()
        return dashboard_id


class DashboardRemover:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def remove(self, dashboard_ids: Iterable[str]) -> None:
        """Deletes each dashboard; one failed delete does not stop the rest."""
        for dashboard_id in dashboard_ids:
            try:
                response = await self.client.delete(f"/api/dashboards/{dashboard_id}")
                response.raise_for_status()
            except httpx.HTTPError as error:
                print(f"Warning: failed to delete dashboard {dashboard_id}: {error}")


async def remove_run_dashboards(
    remover: DashboardRemover, seeded: SeededDashboards, created: set[str]
) -> None:
    """The run's cleanup: dashboards the agent made, then the seeds."""
    await remover.remove(sorted(created - seeded.ids()))
    await remover.remove(sorted(seeded.ids()))
