from sqlalchemy import update

from src.api.data_models import DashboardOrm
from src.api.repositories import dashboard_writer
from src.api.repositories.dashboard_area_repository import (
    PostgresDashboardAreaRepository,
)
from src.api.services.subscription import AoiType
from tests.api.test_dashboards import PARANA, _create_user
from tests.conftest import async_session_maker

PROTECTED_AREA = {
    "source": "wdpa",
    "src_id": "351784",
    "subtype": "protected-area",
    "name": "Montanhas do Tumucumaque",
}


async def _dashboard(user_id, aoi, eligible_for_subscription):
    dashboard_id = await dashboard_writer.create_dashboard(
        user_id=user_id, name=aoi["name"], aois=[aoi]
    )
    async with async_session_maker() as session:
        await session.execute(
            update(DashboardOrm)
            .where(DashboardOrm.id == dashboard_id)
            .values(eligible_for_subscription=eligible_for_subscription)
        )
        await session.commit()
    return dashboard_id


async def test_list_areas_lists_only_dashboards_with_the_asked_eligibility():
    await _create_user("areas-eligible")
    eligible = await _dashboard("areas-eligible", PROTECTED_AREA, True)
    await _dashboard("areas-eligible", PARANA, False)

    (area,) = await PostgresDashboardAreaRepository().list_areas(
        eligible_for_subscription=True
    )

    assert str(area.dashboard_id) == eligible
    assert area.aoi_type == AoiType.PROTECTED_AREA
    assert area.aoi_id == PROTECTED_AREA["src_id"]


async def test_list_areas_reads_an_upper_case_gadm_source_as_admin():
    await _create_user("areas-gadm")
    await _dashboard("areas-gadm", {**PARANA, "source": "GADM"}, True)

    (area,) = await PostgresDashboardAreaRepository().list_areas(
        eligible_for_subscription=True
    )

    assert area.aoi_type == AoiType.ADMIN
