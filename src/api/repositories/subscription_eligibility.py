"""Keeps each dashboard's eligibility for subscription up to date.

A dashboard is eligible for a dataset while it has a widget for it: an
insight with a chart of the dataset, or a map or alerts widget showing it.
That is integrated alerts for the Integrated alerts email and VIIRS fire
alerts for the Fires email. When a dashboard stops being eligible for a
dataset, its email subscription to it is deleted, and the owner has to
subscribe again once the widget is back. The other dataset is not touched.
"""

from uuid import UUID

from sqlalchemy import exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.datasets.handlers.analytics_handler import (
    INTEGRATED_ALERTS_ID,
    VIIRS_FIRE_ALERTS_ID,
)
from src.api.data_models import (
    DashboardOrm,
    DashboardWidgetOrm,
    InsightChartOrm,
)
from src.api.repositories.subscription_repository import (
    remove_email_subscriptions,
)
from src.api.services.subscription import Dataset


async def _has_widget_for(
    session: AsyncSession, dashboard_id: UUID, dataset_id: int
) -> bool:
    widget = DashboardWidgetOrm
    chart_insights = select(InsightChartOrm.insight_id).where(
        InsightChartOrm.dataset_id == dataset_id
    )
    return bool(
        await session.scalar(
            select(
                exists().where(
                    widget.dashboard_id == dashboard_id,
                    or_(
                        widget.insight_id.in_(chart_insights),
                        widget.config["dataset"]["dataset_id"].astext
                        == str(dataset_id),
                    ),
                )
            )
        )
    )


async def refresh_subscription_eligibility(
    session: AsyncSession, dashboard_id: UUID
) -> None:
    """Recomputes the dashboard's eligibility inside the caller's
    transaction, after its widgets changed."""
    await session.flush()
    alerts = await _has_widget_for(session, dashboard_id, INTEGRATED_ALERTS_ID)
    fires = await _has_widget_for(session, dashboard_id, VIIRS_FIRE_ALERTS_ID)
    # Setting updated_at to itself keeps the dashboard's "last updated"
    # time, which only the owner's own edits should move.
    await session.execute(
        update(DashboardOrm)
        .where(DashboardOrm.id == dashboard_id)
        .values(
            eligible_for_subscription=alerts,
            eligible_for_viirs_subscription=fires,
            updated_at=DashboardOrm.updated_at,
        )
    )
    lost = [
        dataset
        for dataset, eligible in (
            (Dataset.INTEGRATED_ALERTS, alerts),
            (Dataset.VIIRS, fires),
        )
        if not eligible
    ]
    if lost:
        await remove_email_subscriptions(session, dashboard_id, lost)
