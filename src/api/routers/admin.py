"""Superuser-only admin endpoints (manage other users)."""

import csv
import io
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.auth.dependencies import _orm_to_user_model, require_superuser
from src.api.data_models import UserOrm, UserType
from src.api.repositories.dashboard_area_repository import (
    get_dashboard_area_repository,
)
from src.api.repositories.subscription_repository import (
    get_subscription_repository,
)
from src.api.schemas import (
    UserModel,
    UserTypeUpdateRequest,
)
from src.api.services.dashboard_areas import (
    DashboardArea,
    DashboardAreaRepository,
)
from src.api.services.subscription import (
    Subscription,
    SubscriptionRepository,
)
from src.shared.database import get_session_from_pool_dependency

router = APIRouter()

_EXPORT_COLUMNS: tuple[str, ...] = (
    "id",
    "name",
    "email",
    "created_at",
    "updated_at",
    "user_type",
    "first_name",
    "last_name",
    "profile_description",
    "sector_code",
    "role_code",
    "job_title",
    "company_organization",
    "country_code",
    "preferred_language_code",
    "gis_expertise_level",
    "areas_of_interest",
    "has_profile",
    "topics",
    "receive_news_emails",
    "help_test_features",
    "terms_accepted_at",
    "terms_version",
    "first_seen_at",
    "rw_apps",
)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return ";".join(str(item) for item in value)
    return str(value)


@router.get("/api/admin/users", response_model=list[UserModel])
async def list_users(
    email: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _superuser: UserModel = Depends(require_superuser),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """
    List users for superuser administration.

    Optional case-insensitive substring filter on email. Pagination via
    `limit` (default 50, max 200) and `offset` (default 0). Ordered by
    `created_at DESC, id ASC` for deterministic paging.
    """
    stmt = select(UserOrm)
    if email is not None:
        stmt = stmt.where(func.lower(UserOrm.email).contains(email.lower()))
    stmt = stmt.order_by(UserOrm.created_at.desc(), UserOrm.id.asc())
    stmt = stmt.offset(offset).limit(limit)

    result = await session.execute(stmt)
    users = result.scalars().all()
    return [_orm_to_user_model(u) for u in users]


@router.patch("/api/admin/users/{user_id}/user-type", response_model=UserModel)
async def update_user_type(
    user_id: str,
    body: UserTypeUpdateRequest,
    superuser: UserModel = Depends(require_superuser),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """Set a user's user_type. Superuser-only."""
    result = await session.execute(
        select(UserOrm).where(UserOrm.id == user_id)
    )
    target = result.scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")

    if target.id == superuser.id and body.user_type != UserType.SUPERUSER:
        raise HTTPException(
            status_code=400,
            detail="Superusers cannot demote themselves",
        )

    target.user_type = body.user_type.value
    target.updated_at = datetime.now()

    await session.commit()
    await session.refresh(target)

    return _orm_to_user_model(target)


@router.get("/api/admin/users/export")
async def export_users(
    format: str = Query("csv"),
    _superuser: UserModel = Depends(require_superuser),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """Superuser-only full export of the users table.

    Currently supports `format=csv` only; the `format` param exists so other
    serializations (e.g. JSON) can be added without changing the URL.
    """
    if format != "csv":
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported format {format!r}; only 'csv' is currently "
                "supported"
            ),
        )

    result = await session.execute(
        select(UserOrm).order_by(UserOrm.created_at.desc(), UserOrm.id.asc())
    )
    users = result.scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(_EXPORT_COLUMNS)
    for u in users:
        writer.writerow([_csv_cell(getattr(u, c)) for c in _EXPORT_COLUMNS])

    filename = f"gnw-users-{datetime.now(timezone.utc).date().isoformat()}.csv"
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/admin/subscriptions", response_model=list[Subscription])
async def list_subscriptions(
    _superuser: UserModel = Depends(require_superuser),
    repository: SubscriptionRepository = Depends(get_subscription_repository),
):
    """All active dashboard subscriptions to AOI datasets. Superuser-only."""
    return await repository.list_active()


@router.get("/api/admin/dashboards", response_model=list[DashboardArea])
async def list_dashboards(
    eligible_for_subscription: bool,
    _superuser: UserModel = Depends(require_superuser),
    repository: DashboardAreaRepository = Depends(
        get_dashboard_area_repository
    ),
):
    """List every user's dashboard areas with this eligibility for
    subscription. Superuser-only."""
    return await repository.list_areas(eligible_for_subscription)
