"""The user's dashboards with their email-subscribed datasets, from
Postgres."""

from collections import defaultdict
from typing import Optional
from uuid import UUID

from sqlalchemy import select

from src.api.data_models import DashboardAoiOrm, DashboardOrm, SubscriptionOrm
from src.api.services.monitored_dashboards import MonitoredDashboard
from src.api.services.subscription import SubscriptionChannel
from src.shared.database import get_session_from_pool


class PostgresMonitoredDashboards:
    async def list_for_user(self, user_id: str) -> list[MonitoredDashboard]:
        """Each dashboard with its first area, oldest dashboard first."""
        return await self.dashboards(user_id, DashboardOrm.user_id == user_id)

    async def get_for_user(
        self, user_id: str, dashboard_id: str
    ) -> Optional[MonitoredDashboard]:
        try:
            target = UUID(dashboard_id)
        except ValueError:
            return None
        dashboards = await self.dashboards(
            user_id,
            DashboardOrm.user_id == user_id,
            DashboardOrm.id == target,
        )
        return dashboards[0] if dashboards else None

    async def dashboards(
        self, user_id: str, *conditions
    ) -> list[MonitoredDashboard]:
        dashboards_query = (
            select(
                DashboardOrm.id,
                DashboardOrm.name,
                DashboardOrm.eligible_for_subscription,
                DashboardOrm.created_at,
                DashboardAoiOrm.source,
                DashboardAoiOrm.src_id,
                DashboardAoiOrm.subtype,
                DashboardAoiOrm.name.label("aoi_name"),
            )
            .join(
                DashboardAoiOrm,
                DashboardAoiOrm.dashboard_id == DashboardOrm.id,
            )
            .where(*conditions)
            .order_by(DashboardOrm.id, DashboardAoiOrm.position)
            .distinct(DashboardOrm.id)
        )
        subscriptions_query = select(
            SubscriptionOrm.dashboard_id, SubscriptionOrm.dataset
        ).where(
            SubscriptionOrm.user_id == user_id,
            SubscriptionOrm.channel == SubscriptionChannel.EMAIL,
        )
        async with get_session_from_pool() as session:
            rows = (await session.execute(dashboards_query)).all()
            subscriptions = (await session.execute(subscriptions_query)).all()

        datasets_by_dashboard = defaultdict(list)
        for subscription in subscriptions:
            datasets_by_dashboard[subscription.dashboard_id].append(
                subscription.dataset.value
            )
        dashboards = []
        for row in sorted(rows, key=lambda row: row.created_at):
            dashboards.append(
                MonitoredDashboard(
                    id=row.id,
                    name=row.name,
                    aoi={
                        "source": row.source,
                        "src_id": row.src_id,
                        "subtype": row.subtype,
                        "name": row.aoi_name,
                    },
                    monitored_datasets=tuple(datasets_by_dashboard[row.id]),
                    can_be_monitored=row.eligible_for_subscription,
                )
            )
        return dashboards
