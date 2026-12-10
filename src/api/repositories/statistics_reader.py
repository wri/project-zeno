"""Load stored pulls by id, in the shape of an agent `Statistics` entry.

`generate_insights` takes the ids of the pulls it analyses and loads them
here, so it does not read `statistics` from the agent state.
"""

from typing import Optional
from uuid import UUID

from sqlalchemy import select

from src.api.data_models import StatisticsOrm
from src.shared.database import get_session_from_pool


class StatisticsNotFound(LookupError):
    """Some ids name no pull that the caller can read."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(f"Unknown statistics id(s): {', '.join(missing)}")


def _statistics_entry(row: StatisticsOrm) -> dict:
    aoi_names = list(row.aoi_names or [])
    return {
        "id": str(row.id),
        "dataset_id": row.dataset_id,
        "dataset_name": row.dataset_name,
        "start_date": row.start_date,
        "end_date": row.end_date,
        "source_url": row.source_url,
        "data": {},
        # A pull stored before the column has no map: the analyst then
        # shows the raw aoi_id values. For one area, the one name is right.
        "aoi_id_to_name": row.aoi_id_to_name or {},
        "aoi_names": aoi_names,
        "aoi_ids": list(row.aoi_ids or []),
        "aoi_sources": list(row.aoi_sources or []),
        "parameters": row.parameters,
        "context_layer": row.context_layer,
        "canopy_cover": row.canopy_cover,
    }


def _parse_ids(ids: list[str]) -> tuple[list[UUID], list[str]]:
    parsed, bad = [], []
    for statistics_id in ids:
        try:
            parsed.append(UUID(str(statistics_id).strip()))
        except ValueError:
            bad.append(str(statistics_id))
    return parsed, bad


async def load_statistics(
    ids: list[str], user_id: Optional[str]
) -> list[dict]:
    """The pulls ``ids``, in that order, a repeated id once.

    A pull of another user is treated as not found. A pull with no user
    (a local run) is readable only when ``user_id`` is None too.
    """
    parsed, bad = _parse_ids(ids)
    ids = list(dict.fromkeys([str(u) for u in parsed] + bad))
    found: dict[str, StatisticsOrm] = {}
    if parsed:
        async with get_session_from_pool() as session:
            result = await session.execute(
                select(StatisticsOrm).where(StatisticsOrm.id.in_(parsed))
            )
            found = {
                str(row.id): row
                for row in result.scalars().all()
                if row.user_id == user_id
            }
    missing = bad + [i for i in ids if i not in bad and i not in found]
    if missing:
        raise StatisticsNotFound(missing)
    return [_statistics_entry(found[i]) for i in ids]
