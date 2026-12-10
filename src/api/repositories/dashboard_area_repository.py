"""Every user's dashboard areas, read from Postgres for the analytics
pipelines."""

from sqlalchemy import select

from src.api.data_models import DashboardAoiOrm, DashboardOrm
from src.api.repositories.aoi_types import aoi_type_for_source
from src.api.services.dashboard_areas import (
    DashboardArea,
    DashboardAreaRepository,
)
from src.shared.database import get_session_from_pool


class PostgresDashboardAreaRepository(DashboardAreaRepository):
    async def list_areas(
        self, eligible_for_subscription: bool
    ) -> list[DashboardArea]:
        query = (
            select(
                DashboardOrm.id,
                DashboardAoiOrm.source,
                DashboardAoiOrm.src_id,
            )
            .join(
                DashboardAoiOrm,
                DashboardAoiOrm.dashboard_id == DashboardOrm.id,
            )
            .where(
                DashboardOrm.eligible_for_subscription
                == eligible_for_subscription
            )
        )
        async with get_session_from_pool() as session:
            rows = (await session.execute(query)).all()
        return [
            DashboardArea(
                dashboard_id=row.id,
                aoi_type=aoi_type_for_source(row.source),
                aoi_id=row.src_id,
            )
            for row in rows
        ]


def get_dashboard_area_repository() -> DashboardAreaRepository:
    return PostgresDashboardAreaRepository()
