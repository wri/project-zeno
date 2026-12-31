"""Dashboard management endpoints.

A dashboard is a persistent, curated collection of insights, layers and AOIs.
Widgets reference insights (payloads are expanded on the single-dashboard
endpoint so the frontend renders them like insights); AOIs are stored as
canonical (source, src_id, subtype) references plus a display name, never
geometry. Widgets optionally belong to a section — one level of grouping,
with the ungrouped widgets rendering above the first section.
Same access rules as insights (own + public read, owner-only edit,
admin/superuser override, 404 for not-found *and* not-owned), with one twist:
publishing a dashboard cascades ``is_public=True`` to its referenced insights,
otherwise a public dashboard renders empty for viewers.

An analysis template builds a whole section in one request
(``POST .../sections/from-template``). The result is a normal section.
"""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.agent.datasets.handlers.analytics_handler import (
    INTEGRATED_ALERTS_ID,
    AnalyticsHandler,
)
from src.agent.i18n import t
from src.api.auth.dependencies import optional_auth, require_auth
from src.api.data_models import DashboardOrm, InsightOrm, UserType
from src.api.repositories import dashboard_writer
from src.api.repositories.insight_access import (
    is_visible_to_user as insight_is_visible_to_user,
)
from src.api.routers.fire_alerts import get_fire_alerts_list_service
from src.api.routers.insights import (
    _row_to_response as _insight_row_to_response,
)
from src.api.schemas import (
    AnalysisTemplateResponse,
    DashboardAlertsSummaryRequest,
    DashboardAlertsSummaryResponse,
    DashboardAoiResponse,
    DashboardCreateRequest,
    DashboardDatasetSubscription,
    DashboardFireAlertsSummaryRequest,
    DashboardFireAlertsSummaryResponse,
    DashboardPublicToggleRequest,
    DashboardPublicToggleResponse,
    DashboardResponse,
    DashboardSectionCreateRequest,
    DashboardSectionResponse,
    DashboardSectionUpdateRequest,
    DashboardSubscriptionEligibility,
    DashboardUpdateRequest,
    DashboardWidgetCreateRequest,
    DashboardWidgetResponse,
    DashboardWidgetUpdateRequest,
    SectionFromTemplateRequest,
    SectionFromTemplateResponse,
    UserModel,
)
from src.api.services.analysis_inputs import inputs_by_insight
from src.api.services.analysis_templates.builder import (
    DashboardGoneError,
    NoAreaError,
    TemplateError,
    apply_template,
)
from src.api.services.analysis_templates.registry import (
    TEMPLATES,
    get_template,
)
from src.api.services.dashboard_alerts import (
    AlertsSource,
    AnalyticsAlertsSource,
    DashboardAlertsService,
    InvalidPeriodError,
)
from src.api.services.dashboard_aoi import dashboard_aoi
from src.api.services.dashboard_fire_alerts import DashboardFireAlertsService
from src.api.services.fire_alerts_list import FireAlertsListService
from src.api.services.subscription import (
    Dataset,
    SubscriptionChannel,
    eligible_datasets,
)
from src.shared.database import get_session_from_pool_dependency
from src.shared.logging_config import get_logger
from src.shared.tile_urls import absolutize_widget_config

logger = get_logger(__name__)

router = APIRouter()


def _is_privileged(user: Optional[UserModel]) -> bool:
    return user is not None and user.user_type in (
        UserType.ADMIN,
        UserType.SUPERUSER,
    )


def _sees_subscriptions(row: DashboardOrm, user: Optional[UserModel]) -> bool:
    """Subscriptions are shown to the dashboard owner and to superusers,
    not to admins."""
    return user is not None and (
        row.user_id == user.id or user.user_type == UserType.SUPERUSER
    )


def _subscriptions_response(row: DashboardOrm) -> dict:
    """The subscribed channels, listed for every dataset."""
    on = {(s.dataset, s.channel) for s in row.subscriptions}
    return {
        dataset: DashboardDatasetSubscription(
            channels=[c for c in SubscriptionChannel if (dataset, c) in on]
        )
        for dataset in Dataset
    }


def _row_to_response(
    row: DashboardOrm,
    insights_by_id: Optional[dict] = None,
    viewer: Optional[UserModel] = None,
    inputs_by_id: Optional[dict] = None,
) -> DashboardResponse:
    """Map a dashboard row (aois + sections + widgets loaded) to the response.

    ``insights_by_id`` carries the pre-loaded insight rows the viewer may see;
    widgets referencing anything else keep ``insight=None``. ``inputs_by_id``
    holds their ``analysis_inputs`` (see ``inputs_by_insight``). Subscriptions
    are included only for a viewer allowed to see them.
    """
    insights_by_id = insights_by_id or {}
    inputs_by_id = inputs_by_id or {}
    eligible = eligible_datasets(row)
    return DashboardResponse(
        id=row.id,
        user_id=row.user_id,
        name=row.name,
        description=row.description,
        is_public=row.is_public,
        eligible_for_subscription=row.eligible_for_subscription,
        eligibility=DashboardSubscriptionEligibility(
            integrated_alerts=Dataset.INTEGRATED_ALERTS in eligible,
            viirs=Dataset.VIIRS in eligible,
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        aois=[
            DashboardAoiResponse.model_validate(aoi) for aoi in row.aois or []
        ],
        sections=[
            DashboardSectionResponse.model_validate(section)
            for section in row.sections or []
        ],
        widgets=[
            DashboardWidgetResponse(
                id=widget.id,
                position=widget.position,
                section_id=widget.section_id,
                widget_type=widget.widget_type,
                insight_id=widget.insight_id,
                config=absolutize_widget_config(widget.config) or {},
                created_at=widget.created_at,
                insight=(
                    _insight_row_to_response(
                        insights_by_id[widget.insight_id],
                        inputs_by_id.get(widget.insight_id),
                    )
                    if widget.insight_id in insights_by_id
                    else None
                ),
            )
            for widget in row.widgets or []
        ],
        subscriptions=(
            _subscriptions_response(row)
            if _sees_subscriptions(row, viewer)
            else None
        ),
    )


async def _get_owned_dashboard(
    dashboard_id: UUID, user: UserModel
) -> DashboardOrm:
    """Load a dashboard the user may edit, or raise 404 (not-found and
    not-owned are indistinguishable, like insights)."""
    row = await dashboard_writer.get_dashboard(dashboard_id)
    if row is None or (row.user_id != user.id and not _is_privileged(user)):
        raise HTTPException(status_code=404, detail="Dashboard not found")
    return row


async def _refetch_dashboard(dashboard_id) -> DashboardOrm:
    """Re-load a dashboard just written to; 404 only on a concurrent delete."""
    row = await dashboard_writer.get_dashboard(dashboard_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    return row


async def _expanded_response(
    row: DashboardOrm, user: Optional[UserModel], session: AsyncSession
) -> DashboardResponse:
    """The dashboard response with the widget insights the viewer may see.

    Own + public insights; read-through access for private insights on
    public dashboards is deliberately not granted. Privileged users see
    everything.
    """
    insight_ids = [w.insight_id for w in row.widgets if w.insight_id]
    insights_by_id = {}
    inputs_by_id: dict = {}
    if insight_ids:
        result = await session.execute(
            select(InsightOrm)
            .options(selectinload(InsightOrm.charts))
            .where(InsightOrm.id.in_(insight_ids))
        )
        user_id = user.id if user else None
        insights_by_id = {
            insight.id: insight
            for insight in result.scalars().all()
            if insight_is_visible_to_user(insight, user_id)
            or _is_privileged(user)
        }
        inputs_by_id = await inputs_by_insight(
            session, list(insights_by_id.values())
        )
    return _row_to_response(row, insights_by_id, user, inputs_by_id)


@router.post(
    "/api/dashboards",
    response_model=DashboardResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_dashboard(
    body: DashboardCreateRequest,
    user: UserModel = Depends(require_auth),
):
    """Create a dashboard for one area (MVP: exactly one AOI)."""
    dashboard_id = await dashboard_writer.create_dashboard(
        user_id=user.id,
        name=body.name or body.aois[0].name,
        description=body.description,
        aois=[aoi.model_dump() for aoi in body.aois],
    )
    return _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )


@router.get("/api/dashboards", response_model=list[DashboardResponse])
async def list_dashboards(
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """List the authenticated user's dashboards, newest first."""
    result = await session.execute(
        select(DashboardOrm)
        .options(
            selectinload(DashboardOrm.aois),
            selectinload(DashboardOrm.sections),
            selectinload(DashboardOrm.widgets),
            selectinload(DashboardOrm.subscriptions),
        )
        .where(DashboardOrm.user_id == user.id)
        .order_by(DashboardOrm.created_at.desc())
    )
    return [
        _row_to_response(row, viewer=user) for row in result.scalars().all()
    ]


@router.get("/api/dashboards/{dashboard_id}", response_model=DashboardResponse)
async def get_dashboard(
    dashboard_id: UUID,
    user: Optional[UserModel] = Depends(optional_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """
    Get a single dashboard with widget insight payloads expanded.

    Public dashboards can be accessed by anyone; private ones require
    authentication and ownership. Same read rule as
    `src.api.repositories.dashboard_access` (used by the agent tools), plus
    the admin/superuser override and HTTP error semantics.
    """
    row = await dashboard_writer.get_dashboard(dashboard_id)
    if not row:
        raise HTTPException(status_code=404, detail="Dashboard not found")

    if not row.is_public:
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        if row.user_id != user.id and not _is_privileged(user):
            raise HTTPException(status_code=404, detail="Dashboard not found")

    return await _expanded_response(row, user, session)


def get_alerts_source() -> AlertsSource:
    handler = AnalyticsHandler()
    return AnalyticsAlertsSource(handler, handler.BASE_URL)


def get_dashboard_alerts_service(
    source: AlertsSource = Depends(get_alerts_source),
) -> DashboardAlertsService:
    return DashboardAlertsService(source)


@router.post(
    "/api/dashboards/alerts-summary",
    response_model=DashboardAlertsSummaryResponse,
)
async def summarize_dashboard_alerts(
    body: DashboardAlertsSummaryRequest,
    user: UserModel = Depends(require_auth),
    service: DashboardAlertsService = Depends(get_dashboard_alerts_service),
):
    """High and highest confidence integrated alerts area in each
    dashboard's AOI over the requested period, by default the week ending
    on the latest alert date. Low confidence alerts are left out, as in the
    dashboard alerts widget.

    The AOI is any area the alerts list takes. An area whose alerts are not
    ready within the summary's time limit is null this time; the analytics
    API keeps computing, so a later request gets them."""
    rows = await dashboard_writer.get_visible_dashboards_with_dataset(
        body.dashboard_ids, user.id, INTEGRATED_ALERTS_ID
    )
    try:
        report = await service.summarize(
            {row.id: dashboard_aoi(row) for row in rows},
            body.start_date,
            body.end_date,
        )
    except InvalidPeriodError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        )
    return DashboardAlertsSummaryResponse.model_validate(
        report, from_attributes=True
    )


def get_dashboard_fire_alerts_service(
    source: FireAlertsListService = Depends(get_fire_alerts_list_service),
) -> DashboardFireAlertsService:
    return DashboardFireAlertsService(source)


@router.post(
    "/api/dashboards/fire-alerts-summary",
    response_model=DashboardFireAlertsSummaryResponse,
)
async def summarize_dashboard_fire_alerts(
    body: DashboardFireAlertsSummaryRequest,
    user: UserModel = Depends(require_auth),
    service: DashboardFireAlertsService = Depends(
        get_dashboard_fire_alerts_service
    ),
):
    """High and nominal confidence VIIRS fire alerts in each dashboard's AOI
    in the week to the latest fire alert date, for the dashboards with a fire
    alerts chart or map.

    Admin areas, protected areas, key biodiversity areas, indigenous lands
    and custom areas only. An area whose alerts are not ready within the summary's time limit
    is null this time."""
    rows = await dashboard_writer.get_visible_dashboards_eligible_for_fires(
        body.dashboard_ids, user.id
    )
    report = await service.summarize(
        {row.id: dashboard_aoi(row) for row in rows}
    )
    return DashboardFireAlertsSummaryResponse.model_validate(
        report, from_attributes=True
    )


@router.patch(
    "/api/dashboards/{dashboard_id}", response_model=DashboardResponse
)
async def update_dashboard(
    dashboard_id: UUID,
    body: DashboardUpdateRequest,
    user: UserModel = Depends(require_auth),
):
    """Rename a dashboard or update its description (owner only)."""
    await _get_owned_dashboard(dashboard_id, user)
    await dashboard_writer.update_dashboard(
        dashboard_id, name=body.name, description=body.description
    )
    return _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )


@router.patch(
    "/api/dashboards/{dashboard_id}/public",
    response_model=DashboardPublicToggleResponse,
)
async def toggle_dashboard_public(
    dashboard_id: UUID,
    body: DashboardPublicToggleRequest,
    user: UserModel = Depends(require_auth),
):
    """Set or unset is_public on a dashboard owned by the authenticated user.

    Publishing cascades ``is_public=True`` to all insights referenced by the
    dashboard's widgets; the response lists the insight ids it publicized.
    Unpublishing does not cascade.
    """
    await _get_owned_dashboard(dashboard_id, user)
    publicized = await dashboard_writer.set_dashboard_public(
        dashboard_id, body.is_public
    )
    base = _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )
    return DashboardPublicToggleResponse(
        **base.model_dump(),
        publicized_insight_ids=[UUID(i) for i in publicized or []],
    )


@router.post(
    "/api/dashboards/{dashboard_id}/sections",
    response_model=DashboardResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_section(
    dashboard_id: UUID,
    body: DashboardSectionCreateRequest,
    user: UserModel = Depends(require_auth),
):
    """Add a section to a dashboard (owner only).

    Sections group widgets under a heading; a widget joins one by carrying
    its ``section_id``. The section starts empty.
    """
    await _get_owned_dashboard(dashboard_id, user)
    await dashboard_writer.add_section(
        dashboard_id,
        title=body.title,
        description=body.description,
        position=body.position,
    )
    return _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )


@router.patch(
    "/api/dashboards/{dashboard_id}/sections/{section_id}",
    response_model=DashboardResponse,
)
async def update_section(
    dashboard_id: UUID,
    section_id: UUID,
    body: DashboardSectionUpdateRequest,
    user: UserModel = Depends(require_auth),
):
    """Retitle, restate or reorder a section (owner only).

    An explicit null ``description`` clears it; omitting the field leaves
    the existing text alone.
    """
    row = await _get_owned_dashboard(dashboard_id, user)
    if section_id not in {s.id for s in row.sections}:
        raise HTTPException(status_code=404, detail="Section not found")
    description: object = dashboard_writer.UNSET
    if "description" in body.model_fields_set:
        description = body.description
    await dashboard_writer.update_section(
        section_id,
        title=body.title,
        description=description,
        position=body.position,
    )
    return _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )


@router.delete(
    "/api/dashboards/{dashboard_id}/sections/{section_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_section(
    dashboard_id: UUID,
    section_id: UUID,
    delete_widgets: bool = Query(
        False,
        description=(
            "Also delete the widgets in the section. Off by default: the "
            "widgets survive and fall back to the ungrouped top level. "
            "Insights the deleted widgets referenced are left intact."
        ),
    ),
    user: UserModel = Depends(require_auth),
):
    """Delete a section (owner only).

    By default this is a grouping change, not a content deletion: the
    section's widgets stay on the dashboard and fall back to the ungrouped
    top level, renumbered after the widgets already there. Pass
    ``delete_widgets=true`` to remove them with the section.
    """
    row = await _get_owned_dashboard(dashboard_id, user)
    if section_id not in {s.id for s in row.sections}:
        raise HTTPException(status_code=404, detail="Section not found")
    await dashboard_writer.remove_section(
        section_id, delete_widgets=delete_widgets
    )


@router.post(
    "/api/dashboards/{dashboard_id}/widgets",
    response_model=DashboardResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_widget(
    dashboard_id: UUID,
    body: DashboardWidgetCreateRequest,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """Add a widget to a dashboard (owner only).

    Insight widgets must reference an insight the user can see (own or
    public) — the same rule the agent tools apply.
    """
    await _get_owned_dashboard(dashboard_id, user)

    if body.widget_type == "insight":
        if body.insight_id is None:
            raise HTTPException(
                status_code=422,
                detail="insight widgets require an insight_id",
            )
        insight = await session.get(InsightOrm, body.insight_id)
        if insight is None or not (
            insight_is_visible_to_user(insight, user.id)
            or _is_privileged(user)
        ):
            raise HTTPException(status_code=404, detail="Insight not found")

    try:
        await dashboard_writer.add_widget(
            dashboard_id,
            widget_type=body.widget_type,
            insight_id=str(body.insight_id) if body.insight_id else None,
            config=body.config,
            position=body.position,
            section_id=str(body.section_id) if body.section_id else None,
        )
    except dashboard_writer.DuplicateInsightWidgetError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="insight is already on this dashboard",
        )
    except dashboard_writer.UnknownSectionError:
        raise HTTPException(status_code=404, detail="Section not found")
    return _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )


@router.patch(
    "/api/dashboards/{dashboard_id}/widgets/{widget_id}",
    response_model=DashboardResponse,
)
async def update_widget(
    dashboard_id: UUID,
    widget_id: UUID,
    body: DashboardWidgetUpdateRequest,
    user: UserModel = Depends(require_auth),
):
    """Reorder a widget, move it between sections, or update its
    presentation config (owner only).

    ``section_id`` is three-valued: omitted leaves the grouping alone, a
    section id moves the widget into that section, an explicit null moves it
    back to the ungrouped top level.
    """
    row = await _get_owned_dashboard(dashboard_id, user)
    if widget_id not in {w.id for w in row.widgets}:
        raise HTTPException(status_code=404, detail="Widget not found")
    section_id: object = dashboard_writer.UNSET
    if "section_id" in body.model_fields_set:
        section_id = str(body.section_id) if body.section_id else None
    try:
        await dashboard_writer.update_widget(
            widget_id,
            position=body.position,
            config=body.config,
            section_id=section_id,
        )
    except dashboard_writer.UnknownSectionError:
        raise HTTPException(status_code=404, detail="Section not found")
    return _row_to_response(
        await _refetch_dashboard(dashboard_id), viewer=user
    )


@router.delete(
    "/api/dashboards/{dashboard_id}/widgets/{widget_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_widget(
    dashboard_id: UUID,
    widget_id: UUID,
    user: UserModel = Depends(require_auth),
):
    """Remove a widget from a dashboard (owner only); the insight it
    references is left intact."""
    row = await _get_owned_dashboard(dashboard_id, user)
    if widget_id not in {w.id for w in row.widgets}:
        raise HTTPException(status_code=404, detail="Widget not found")
    await dashboard_writer.remove_widget(widget_id)


@router.delete(
    "/api/dashboards/{dashboard_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_dashboard(
    dashboard_id: UUID,
    user: UserModel = Depends(require_auth),
):
    """Delete a dashboard with its widgets (owner only); referenced insights
    are left intact."""
    await _get_owned_dashboard(dashboard_id, user)
    await dashboard_writer.delete_dashboard(dashboard_id)


@router.get(
    "/api/analysis-templates",
    response_model=list[AnalysisTemplateResponse],
)
async def list_analysis_templates(user: UserModel = Depends(require_auth)):
    """List the analysis templates that can build a dashboard section."""
    return [
        AnalysisTemplateResponse(
            name=template.name,
            label=await t(template.label_key, user.preferred_language_code),
            args_schema=template.args_model.model_json_schema(),
            widgets=[widget.kind for widget in template.widgets],
        )
        for template in TEMPLATES
    ]


@router.post(
    "/api/dashboards/{dashboard_id}/sections/from-template",
    response_model=SectionFromTemplateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_section_from_template(
    dashboard_id: UUID,
    body: SectionFromTemplateRequest,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """Build a new section from an analysis template (owner only).

    Pulls the data for the dashboard's first area, makes the template's
    widgets and writes them as one new section after the last one. The
    section is a normal section: it can be edited, moved and deleted.

    The request is synchronous and takes tens of seconds. A failed required
    widget (for example the analytics pull) gives 502 and writes nothing. A
    failed optional widget is left out and named in ``warnings``.
    """
    template = get_template(body.template)
    if template is None:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown analysis template '{body.template}'",
        )
    try:
        args = template.parse_args(body.args)
    except ValidationError as error:
        # The same shape as the FastAPI request validation errors.
        raise HTTPException(
            status_code=422,
            detail=[
                {**e, "loc": ["body", "args", *e["loc"]]}
                for e in jsonable_encoder(
                    error.errors(include_url=False, include_context=False)
                )
            ],
        )
    row = await _get_owned_dashboard(dashboard_id, user)

    try:
        result = await apply_template(
            row,
            template,
            args,
            # The insights belong to the dashboard owner, also when an
            # admin applies the template.
            row.user_id,
            user.preferred_language_code,
        )
    except NoAreaError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except DashboardGoneError:
        raise HTTPException(status_code=404, detail="Dashboard not found")
    except TemplateError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)
        )

    dashboard = await _expanded_response(
        await _refetch_dashboard(dashboard_id), user, session
    )
    return SectionFromTemplateResponse(
        section_id=UUID(result.section_id),
        widget_ids=[UUID(widget_id) for widget_id in result.widget_ids],
        warnings=result.warnings,
        dashboard=dashboard,
    )
