"""Custom areas CRUD endpoints and area naming.

``custom_areas`` holds the drawn GeoJSON list and stays the source of truth.
Every write here also projects the area into the unified ``aois`` and
``user_aois`` tables, in the same transaction, so search cannot fall behind
the CRUD. ``src/api/services/aoi_sync.py`` holds that mirror.
"""

import json
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llms import resilient_structured_output
from src.api.auth.dependencies import require_auth
from src.api.config import APISettings
from src.api.data_models import CustomAreaOrm
from src.api.repositories import custom_area_writer
from src.api.schemas import (
    CustomAreaCreate,
    CustomAreaModel,
    CustomAreaNameRequest,
    CustomAreaNameResponse,
    CustomAreaUploadResponse,
    UploadedAreaSummary,
    UploadFormatInfo,
    UploadRequirements,
    UserModel,
)
from src.api.services.aoi_sync import upsert_custom_aoi
from src.api.services.area_upload import (
    FORMAT_BY_EXTENSION,
    FORMATS,
    MAX_AREA_KM2,
    MAX_FEATURES,
    MAX_UNCOMPRESSED_BYTES,
    MAX_UPLOAD_BYTES,
    NAME_FALLBACK,
    UploadValidationError,
)
from src.api.services.custom_aoi_analytics import (
    CustomAoiAnalyticsService,
    custom_aoi_payload,
)
from src.shared.database import get_session_from_pool_dependency
from src.shared.langfuse_tracing import auxiliary_config
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter()


def get_custom_aoi_analytics_service() -> CustomAoiAnalyticsService:
    return CustomAoiAnalyticsService(
        APISettings.analytics_api_base_url,
        enabled=APISettings.custom_aoi_analytics_enabled,
    )


@router.post("/api/custom_area_name", response_model=CustomAreaNameResponse)
async def custom_area_name(
    request: CustomAreaNameRequest, user: UserModel = Depends(require_auth)
):
    """
    Generate a neutral geographic name for a GeoJSON FeatureCollection of
    bounding boxes. Requires authentication.
    """
    try:
        prompt = """Name this GeoJSON Features from physical geography.
        Pick name in this order:
        1. Most salient intersecting natural feature (range/peak; desert/plateau/basin; river/lake/watershed; coast/gulf/strait; plain/valley)
        2. If none clear, use a broader natural unit (ecoregion/physiographic province/biome or climate/latitude bands)
        3. If still vague, add a directional qualifier (Northern/Upper/Coastal/etc)
        4. Only if needed, append "near [city/town]" for disambiguation (no countries/states)
        Exclude all geopolitical terms and demonyms; avoid disputed/historical polities and sovereignty language.
        Prefer widely used, neutral physical names; do not invent obscure terms.
        You may combine up to two natural units with a preposition.
        Return a name only, strictly ≤50 characters.

        Features: {features}
        """
        response = await resilient_structured_output(
            CustomAreaNameResponse
        ).ainvoke(
            prompt.format(features=request.features[0]),
            # Its own endpoint, so no ambient handler: without this config the
            # call is billed and appears in no trace at all.
            config=auxiliary_config("name_custom_area", user_id=user.id),
        )
        return {"name": response.name}
    except Exception as e:
        logger.exception("Error generating area name: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/custom_areas", response_model=CustomAreaModel)
async def create_custom_area(
    area: CustomAreaCreate,
    background_tasks: BackgroundTasks,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
    analytics_service: CustomAoiAnalyticsService = Depends(
        get_custom_aoi_analytics_service
    ),
):
    """Create a new custom area for the authenticated user.

    The response holds the drawn parts as sent. The area is also mirrored into
    ``aois`` with an ``owner`` link in ``user_aois``, which makes it findable
    through ``GET /api/aois``. An area whose parts give no areal geometry is
    stored, but it is not mirrored, so it does not appear in search.
    """
    custom_area = CustomAreaOrm(
        user_id=user.id,
        name=area.name,
        geometries=[i.model_dump_json() for i in area.geometries],
    )
    session.add(custom_area)
    # Flush so that the mirror can read the row, and its generated id, in this
    # same transaction. The custom_areas row and its aois projection then commit
    # together.
    await session.flush()
    await upsert_custom_aoi(session, area_id=custom_area.id)
    await session.refresh(custom_area)
    await session.commit()
    background_tasks.add_task(
        analytics_service.save, [custom_aoi_payload(custom_area)]
    )

    return CustomAreaModel(
        id=custom_area.id,
        user_id=custom_area.user_id,
        name=custom_area.name,
        created_at=custom_area.created_at,
        updated_at=custom_area.updated_at,
        geometries=[json.loads(i) for i in custom_area.geometries],
    )


@router.post(
    "/api/custom_areas/upload", response_model=CustomAreaUploadResponse
)
async def upload_custom_areas(
    request: Request,
    file: UploadFile,
    background_tasks: BackgroundTasks,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
    analytics_service: CustomAoiAnalyticsService = Depends(
        get_custom_aoi_analytics_service
    ),
):
    """Create custom areas from an uploaded file, one per feature.

    Accepts, as the multipart field ``file``, one of (any other extension
    is a 415; ``GET /api/custom_areas/upload/requirements`` lists the
    formats and limits for the frontend):

    - A ``.csv`` file (UTF-8) with a required ``geom`` column
      (case-insensitive) holding WKT ``POLYGON`` or ``MULTIPOLYGON`` in
      WGS84 lon/lat degrees.
    - A zipped shapefile (``.zip``). The ``.prj`` must be included;
      geometries are reprojected to WGS84 and must be ``Polygon`` or
      ``MultiPolygon``.
    - A GeoJSON file (``.geojson`` or ``.json``): a ``FeatureCollection`` or
      one ``Feature`` in WGS84 lon/lat, each feature with a ``Polygon`` or
      ``MultiPolygon`` geometry.

    Each area takes its name from a ``name`` column, attribute or property
    (case-insensitive), trimmed and cut to 100 characters. A feature with no
    name, or a blank one, is named after the file and its position
    (``plots 3``); one with both ``name`` and ``NAME`` is an error. Every
    other column, attribute or property is stored in the area's
    ``properties``, with a reserved ``_gnw`` object recording the file name,
    the feature's position, its geometry type and whether it was repaired
    (a user ``_gnw`` attribute is kept as ``_gnw_user``).

    Geometries are stored in 2D. An invalid shape (a self-crossing bow tie,
    say) is repaired, and the repaired shape is stored and used for analysis;
    the response marks it ``repaired: true``. A shape with nothing left after
    repair, or a ring whose last point is not its first, is an error.
    Limits: 10 MB (413), 500 features (422), and 1,000,000 ha (10,000 km²)
    per area after repair, measured on the WGS84 ellipsoid (422); the
    response gives each area's ``area_km2``. Validation is all-or-nothing:
    any invalid row fails the whole upload with a 422 whose ``detail.errors``
    lists every problem, indexed by row where the problem belongs to one
    (``"row 3: geom is empty"``), and nothing is created.

    The created areas share one ``upload_batch_id`` (null on drawn areas).
    Each is a regular custom area: it appears in ``GET /api/custom_areas``,
    is mirrored into ``aois``, and is searchable by its owner through
    ``GET /api/aois``; rename and delete use the standard custom-area
    endpoints. The response is deliberately light; refetch the paginated
    list for the full rows. The full guide, including frontend integration,
    is ``docs/area-uploads.md``.
    """
    filename = (file.filename or "").lower()

    def log_upload(
        outcome: str, *, areas: int = 0, repaired: int = 0, errors: int = 0
    ) -> None:
        logger.info(
            "area_upload",
            format=Path(filename).suffix or None,
            file_bytes=file.size,
            areas=areas,
            repaired=repaired,
            outcome=outcome,
            errors=errors,
        )

    upload_format = FORMAT_BY_EXTENSION.get(Path(filename).suffix)
    if upload_format is None:
        log_upload("rejected", errors=1)
        names = [f"{f.label} ({', '.join(f.extensions)})" for f in FORMATS]
        raise HTTPException(
            status_code=415,
            detail=(
                "unsupported file type; upload a "
                f"{', '.join(names[:-1])} or {names[-1]} file"
            ),
        )

    too_large = HTTPException(
        status_code=413,
        detail=(
            "file too large; the limit is "
            f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB"
        ),
    )
    # FastAPI spools the whole body to a temp file before this runs, so neither
    # check bounds the work; they only turn an oversize upload into a clean 413.
    # The real ingress cap belongs in the reverse proxy. The header counts
    # multipart overhead, so allow slack; the chunked read below is the exact cap.
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES + 4096:
        log_upload("rejected", errors=1)
        raise too_large

    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data.extend(chunk)
        if len(data) > MAX_UPLOAD_BYTES:
            log_upload("rejected", errors=1)
            raise too_large

    try:
        features = await run_in_threadpool(
            upload_format.parse, bytes(data), Path(file.filename or "").name
        )
    except UploadValidationError as exc:
        log_upload("rejected", errors=len(exc.errors))
        raise HTTPException(status_code=422, detail={"errors": exc.errors})

    batch_id = uuid4()
    areas = [
        CustomAreaOrm(
            user_id=user.id,
            name=feature.name,
            geometries=[feature.geometry],
            properties=feature.properties,
            upload_batch_id=batch_id,
        )
        for feature in features
    ]
    session.add_all(areas)
    try:
        # Flush so that the mirror can read the rows, and their generated ids,
        # in this same transaction. The rows and their aois projection then
        # commit together.
        await session.flush()
        await upsert_custom_aoi(session, area_ids=[area.id for area in areas])
        await session.commit()
    except Exception:
        # The request still fails as a 500; this keeps the upload in the log.
        log_upload("failed", errors=1)
        raise
    background_tasks.add_task(
        analytics_service.save, [custom_aoi_payload(area) for area in areas]
    )
    log_upload(
        "created",
        areas=len(areas),
        repaired=sum(feature.repaired for feature in features),
    )

    return CustomAreaUploadResponse(
        upload_batch_id=batch_id,
        areas=[
            UploadedAreaSummary(
                id=area.id,
                name=area.name,
                repaired=feature.repaired,
                area_km2=feature.area_km2,
            )
            for area, feature in zip(areas, features, strict=True)
        ],
    )


@router.get(
    "/api/custom_areas/upload/requirements", response_model=UploadRequirements
)
async def upload_requirements(response: Response) -> UploadRequirements:
    """The rules ``POST /api/custom_areas/upload`` enforces. No sign-in.

    Every value comes from the constants the upload itself checks, so the
    frontend can show the rules without copying them.
    """
    response.headers["Cache-Control"] = "public, max-age=3600"
    return UploadRequirements(
        formats=[
            UploadFormatInfo(
                label=f.label, extensions=list(f.extensions), note=f.note
            )
            for f in FORMATS
        ],
        max_file_bytes=MAX_UPLOAD_BYTES,
        max_uncompressed_bytes=MAX_UNCOMPRESSED_BYTES,
        max_areas=MAX_FEATURES,
        max_area_km2=MAX_AREA_KM2,
        min_area_km2=None,
        buffer=None,
        name_fallback=NAME_FALLBACK,
    )


@router.get("/api/custom_areas", response_model=list[CustomAreaModel])
async def list_custom_areas(
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """List the custom areas belonging to the authenticated user, newest first.

    When more results are available, the next page offset is returned in the
    ``X-Next-Offset`` response header.

    This reads ``custom_areas`` and returns the drawn parts unchanged. It is
    not the search surface; use ``GET /api/aois?source=custom`` for that.
    """
    stmt = (
        select(CustomAreaOrm)
        .filter_by(user_id=user.id)
        .order_by(CustomAreaOrm.created_at.desc(), CustomAreaOrm.id)
        # Fetch one extra row to determine whether more pages exist.
        .limit(limit + 1)
        .offset(offset)
    )
    result = await session.execute(stmt)
    areas = list(result.scalars().all())
    if len(areas) > limit:
        areas = areas[:limit]
        response.headers["X-Next-Offset"] = str(offset + limit)
    results = []
    for area in areas:
        area.geometries = [json.loads(i) for i in area.geometries]
        results.append(area)
    return results


@router.get("/api/custom_areas/{area_id}", response_model=CustomAreaModel)
async def get_custom_area(
    area_id: UUID,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
):
    """Get a specific custom area by ID.

    This reads ``custom_areas`` and returns the drawn parts unchanged.
    """
    stmt = select(CustomAreaOrm).filter_by(id=area_id, user_id=user.id)
    result = await session.execute(stmt)
    custom_area = result.scalars().first()

    if not custom_area:
        raise HTTPException(status_code=404, detail="Custom area not found")

    return CustomAreaModel(
        id=custom_area.id,
        user_id=custom_area.user_id,
        name=custom_area.name,
        created_at=custom_area.created_at,
        updated_at=custom_area.updated_at,
        geometries=[json.loads(i) for i in custom_area.geometries],
        properties=custom_area.properties,
        upload_batch_id=custom_area.upload_batch_id,
    )


@router.patch("/api/custom_areas/{area_id}", response_model=CustomAreaModel)
async def update_custom_area_name(
    area_id: UUID,
    payload: dict,
    background_tasks: BackgroundTasks,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
    analytics_service: CustomAoiAnalyticsService = Depends(
        get_custom_aoi_analytics_service
    ),
):
    """Update the name of a custom area.

    The request body is ``{"name": "<new name>"}``. The mirrored ``aois`` row
    is renamed in the same transaction.
    """
    area = await custom_area_writer.get_owned_custom_area(
        session, user.id, area_id
    )
    if not area:
        raise HTTPException(status_code=404, detail="Custom area not found")
    await custom_area_writer.update_custom_area_name(
        session, area, payload["name"]
    )
    await session.commit()
    background_tasks.add_task(
        analytics_service.save, [custom_aoi_payload(area)]
    )

    return CustomAreaModel(
        id=area.id,
        user_id=area.user_id,
        name=area.name,
        created_at=area.created_at,
        updated_at=area.updated_at,
        geometries=[json.loads(i) for i in area.geometries],
        properties=area.properties,
        upload_batch_id=area.upload_batch_id,
    )


@router.delete("/api/custom_areas/{area_id}", status_code=204)
async def delete_custom_area(
    area_id: UUID,
    background_tasks: BackgroundTasks,
    user: UserModel = Depends(require_auth),
    session: AsyncSession = Depends(get_session_from_pool_dependency),
    analytics_service: CustomAoiAnalyticsService = Depends(
        get_custom_aoi_analytics_service
    ),
):
    """Delete a custom area.

    The mirrored ``aois`` row is deleted in the same transaction, and the
    ``user_aois`` foreign key cascades, so no owner link survives the area.
    """
    area = await custom_area_writer.get_owned_custom_area(
        session, user.id, area_id
    )
    if not area:
        raise HTTPException(status_code=404, detail="Custom area not found")
    await custom_area_writer.delete_custom_area(session, area)
    await session.commit()
    background_tasks.add_task(analytics_service.delete, area_id)
    return {"detail": f"Area {area_id} deleted successfully"}
