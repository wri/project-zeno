from datetime import date, datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Union
from uuid import UUID

from geojson_pydantic import Polygon
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    alias_generators,
    computed_field,
    field_validator,
    model_validator,
)
from typing_extensions import TypedDict

from src.agent.datasets.layer_refs import (
    LayerRef,
    LayerRegistryEntry,
    ResolvedLayer,
    UnresolvedLayer,
)
from src.api.data_models import AoiRelationship, UserType
from src.api.services.subscription import Dataset, SubscriptionChannel
from src.api.services.widget_configs import is_renderable_imagery
from src.api.user_profile_configs.countries import COUNTRIES
from src.api.user_profile_configs.gis_expertise import GIS_EXPERTISE_LEVELS
from src.api.user_profile_configs.languages import LANGUAGES
from src.api.user_profile_configs.sectors import SECTOR_ROLES, SECTORS
from src.api.user_profile_configs.topics import TOPICS


class ThreadModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    user_id: str
    agent_id: str
    name: str
    is_public: bool
    created_at: datetime
    updated_at: datetime


class CustomAreaNameRequest(BaseModel):
    type: str = Field(
        "FeatureCollection", description="Type must be FeatureCollection"
    )
    features: list = Field(..., description="Array of GeoJSON Feature objects")


class CustomAreaNameResponse(BaseModel):
    name: str = Field(
        ...,
        description="Generated geographic name for the area",
        max_length=100,
    )

    @field_validator("name", mode="before")
    def truncate_area_name(cls, value):
        if isinstance(value, str) and len(value) > 100:
            return value[:100]
        return value


class ThreadNameOutput(BaseModel):
    name: str = Field(
        ...,
        description="Generated name for thread",
        max_length=50,
    )

    @field_validator("name", mode="before")
    def truncate_thread_name(cls, value):
        if isinstance(value, str) and len(value) > 50:
            return value[:50]
        return value


def _rw_apps(extra_user_data: Any) -> Optional[List[str]]:
    """The app names in RW's ``extraUserData.apps``, or None if unusable."""
    apps = (
        extra_user_data.get("apps")
        if isinstance(extra_user_data, dict)
        else None
    )
    if not isinstance(apps, list):
        return None
    names = dict.fromkeys(
        app.strip() for app in apps if isinstance(app, str) and app.strip()
    )
    return list(names) or None


class UserModel(BaseModel):
    """User model with relationships to threads and custom areas."""

    model_config = ConfigDict(
        alias_generator=alias_generators.to_camel,
        from_attributes=True,
        populate_by_name=True,
    )
    id: str
    name: str
    email: str
    created_at: datetime
    updated_at: datetime
    threads: list[ThreadModel] = []
    user_type: UserType = UserType.REGULAR

    # New profile fields - Basic
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    profile_description: Optional[str] = Field(
        None, description="What are you looking for or trying to do with Zeno?"
    )

    # New profile fields - Detailed
    sector_code: Optional[str] = None
    role_code: Optional[str] = None
    job_title: Optional[str] = None
    company_organization: Optional[str] = None
    country_code: Optional[str] = None
    preferred_language_code: Optional[str] = None
    gis_expertise_level: Optional[str] = None
    areas_of_interest: Optional[str] = None
    topics: Optional[List[str]] = None
    receive_news_emails: bool = False
    help_test_features: bool = False
    has_profile: bool = False

    # Set by the server; see terms_accepted below.
    terms_accepted_at: Optional[datetime] = None
    terms_version: Optional[str] = None

    # Signup origin, written once by the first login (_get_or_create_user):
    # when the person first entered GNW and which apps their RW account was
    # registered with then ("gfw" for an existing GFW account).
    first_seen_at: Optional[datetime] = None
    rw_apps: Optional[List[str]] = None

    @model_validator(mode="before")
    @classmethod
    def lift_rw_apps(cls, data: Any) -> Any:
        # RW's /auth/user/me nests the account's apps under extraUserData.
        # The live shape is unconfirmed, so anything unexpected becomes None.
        if isinstance(data, dict) and "extraUserData" in data:
            data = {**data, "rw_apps": _rw_apps(data["extraUserData"])}
        return data

    @computed_field  # type: ignore[prop-decorator]
    @property
    def terms_accepted(self) -> bool:
        """Whether the person has accepted the terms.

        True once the consent screen has recorded an acceptance
        (``terms_accepted_at``, stamped by the server whenever
        PATCH /api/auth/profile carries ``terms_version``), or when the
        person completed the legacy onboarding form (``has_profile``). That
        form required ticking the terms box, so a completed legacy profile
        implies acceptance and those rows are not backfilled:
        ``terms_accepted_at`` stays null for them.
        """
        return self.terms_accepted_at is not None or self.has_profile

    @field_validator("created_at", "updated_at", mode="before")
    def parse_dates(cls, value):
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value).replace(tzinfo=None)
            except ValueError:
                return value
        return value

    @field_validator("sector_code")
    def validate_sector_code(cls, v):
        if v is not None and v not in SECTORS:
            raise ValueError(f"Invalid sector code: {v}")
        return v

    @field_validator("role_code")
    def validate_role_code(cls, v, info):
        if v is not None:
            sector_code = info.data.get("sector_code")
            if sector_code and sector_code in SECTOR_ROLES:
                if v not in SECTOR_ROLES[sector_code]:
                    raise ValueError(
                        f"Invalid role code: {v} for sector: {sector_code}"
                    )
            elif v != "other":
                raise ValueError(f"Invalid role code: {v}")
        return v

    @field_validator("country_code")
    def validate_country_code(cls, v):
        if v is not None and v not in COUNTRIES:
            raise ValueError(f"Invalid country code: {v}")
        return v

    @field_validator("preferred_language_code")
    def validate_language_code(cls, v):
        if v is not None and v not in LANGUAGES:
            raise ValueError(f"Invalid language code: {v}")
        return v

    @field_validator("gis_expertise_level")
    def validate_gis_expertise(cls, v):
        if v is not None and v not in GIS_EXPERTISE_LEVELS:
            raise ValueError(f"Invalid GIS expertise level: {v}")
        return v

    @field_validator("topics")
    def validate_topics(cls, v):
        if v is not None:
            if not isinstance(v, list):
                raise ValueError("Topics must be a list")
            for topic in v:
                if topic not in TOPICS:
                    raise ValueError(f"Invalid topic: {topic}")
        return v


class UserTypeUpdateRequest(BaseModel):
    """Request schema for changing a user's user_type via the admin endpoint."""

    user_type: UserType

    @field_validator("user_type")
    def reject_machine(cls, v: UserType) -> UserType:
        if v == UserType.MACHINE:
            raise ValueError(
                "machine user_type cannot be assigned via this endpoint"
            )
        return v


TERMS_VERSION_MAX_LENGTH = 32


class UserProfileUpdateRequest(BaseModel):
    """Request schema for updating user profile fields."""

    # Basic profile fields
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    profile_description: Optional[str] = Field(
        None, description="What are you looking for or trying to do with Zeno?"
    )

    # Detailed profile fields
    sector_code: Optional[str] = None
    role_code: Optional[str] = None
    job_title: Optional[str] = None
    company_organization: Optional[str] = None
    country_code: Optional[str] = None
    preferred_language_code: Optional[str] = None
    gis_expertise_level: Optional[str] = None
    areas_of_interest: Optional[str] = None
    topics: Optional[List[str]] = None
    receive_news_emails: Optional[bool] = None
    help_test_features: Optional[bool] = None
    has_profile: Optional[bool] = None

    # Not Optional: the default is not validated, so explicit null is a 422.
    terms_version: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=TERMS_VERSION_MAX_LENGTH,
        ),
    ] = Field(None, description="Version of the terms being accepted")

    @field_validator("sector_code")
    def validate_sector_code(cls, v):
        if v is not None and v not in SECTORS:
            raise ValueError(f"Invalid sector code: {v}")
        return v

    @field_validator("role_code")
    def validate_role_code(cls, v, info):
        if v is not None:
            sector_code = info.data.get("sector_code")
            if sector_code and sector_code in SECTOR_ROLES:
                if v not in SECTOR_ROLES[sector_code]:
                    raise ValueError(
                        f"Invalid role code: {v} for sector: {sector_code}"
                    )
            elif v != "other":
                raise ValueError(f"Invalid role code: {v}")
        return v

    @field_validator("country_code")
    def validate_country_code(cls, v):
        if v is not None and v not in COUNTRIES:
            raise ValueError(f"Invalid country code: {v}")
        return v

    @field_validator("preferred_language_code")
    def validate_language_code(cls, v):
        if v is not None and v not in LANGUAGES:
            raise ValueError(f"Invalid language code: {v}")
        return v

    @field_validator("gis_expertise_level")
    def validate_gis_expertise(cls, v):
        if v is not None and v not in GIS_EXPERTISE_LEVELS:
            raise ValueError(f"Invalid GIS expertise level: {v}")
        return v

    @field_validator("topics")
    def validate_topics(cls, v):
        if v is not None:
            if not isinstance(v, list):
                raise ValueError("Topics must be a list")
            for topic in v:
                if topic not in TOPICS:
                    raise ValueError(f"Invalid topic: {topic}")
        return v


class ProfilePrefillSuggestion(TypedDict, total=False):
    """Profile fields suggested from the person's MyGFW profile.

    Keys are the ``PATCH /api/auth/profile`` field names (snake_case)
    because the frontend sends the confirmed suggestion back as that body.
    A field that did not map is absent, not null.
    """

    first_name: str
    last_name: str
    job_title: str
    company_organization: str
    sector_code: str
    role_code: str
    country_code: str
    preferred_language_code: str
    topics: List[str]


class ProfilePrefillResponse(BaseModel):
    """Response of ``GET /api/auth/profile/prefill``.

    Either ``found`` with a non-empty suggestion from ``source``, or
    ``found: false`` with ``source`` and ``suggestion`` null.
    """

    found: bool
    source: Optional[Literal["gfw"]] = None
    suggestion: Optional[ProfilePrefillSuggestion] = None


class ProfileConfigResponse(BaseModel):
    """Response schema for profile configuration options."""

    sectors: dict[str, str] = SECTORS
    sector_roles: dict[str, dict[str, str]] = SECTOR_ROLES
    countries: dict[str, str] = COUNTRIES
    languages: dict[str, str] = LANGUAGES
    gis_expertise_levels: dict[str, str] = GIS_EXPERTISE_LEVELS
    topics: dict[str, str] = TOPICS


class QuotaModel(BaseModel):
    """Quota information"""

    model_config = ConfigDict(
        alias_generator=alias_generators.to_camel,
        from_attributes=True,
        populate_by_name=True,
    )
    prompts_used: Optional[int] = Field(
        None, description="Number of prompts used today"
    )
    prompt_quota: Optional[int] = Field(
        None, description="Prompt quota for the user"
    )


class UserWithQuotaModel(UserModel, QuotaModel):
    """User model with quota information."""

    # model_config = ConfigDict(
    #     alias_generator=alias_generators.to_camel,
    #     from_attributes=True,
    #     populate_by_name=True,
    # )
    # prompts_used: Optional[int] = Field(
    #     None, description="Number of prompts used today"
    # )
    # prompt_quota: Optional[int] = Field(None, description="Prompt quota for the user")


class GeometryResponse(BaseModel):
    """One AOI and its geometry, returned by ``GET /api/geometry``."""

    name: str = Field(..., description="Name of the geometry")
    subtype: str = Field(..., description="Subtype of the geometry")
    source: str = Field(..., description="Source of the geometry")
    src_id: int | str = Field(
        ...,
        description=(
            "Source ID of the geometry. An integer only for `kba`, which "
            "stored a numeric id before the AOI tables were unified."
        ),
    )
    geometry: dict = Field(
        ...,
        description=(
            "GeoJSON geometry. The `type` depends on the source: a reference "
            "source returns `MultiPolygon`, and a custom area returns the "
            "drawn parts as `Polygon` or `GeometryCollection`."
        ),
    )


class AOISearchResult(BaseModel):
    """A single AOI returned by the ``GET /api/aois`` search endpoint."""

    source: str = Field(
        ...,
        description=(
            "Source of the AOI (gadm, kba, wdpa, landmark, oil_palm, "
            "rspo_oil_palm, logging, mining, wood_fiber, custom)"
        ),
    )
    src_id: str = Field(..., description="Source-specific ID of the AOI")
    name: str = Field(..., description="Name of the AOI")
    subtype: str = Field(..., description="Subtype of the AOI")
    bbox: List[float] = Field(
        default=[-180.0, -90.0, 180.0, 90.0],
        description=(
            "Bounding box as [west, south, east, north]. The default is the "
            "world bbox, which the search substitutes for a null bbox. `west` "
            "is greater than `east` for an AOI that crosses the antimeridian."
        ),
    )
    score: Optional[float] = Field(
        default=None,
        description=(
            "Rank of the match in [0, 1] when searching by name: the match "
            "tier, whether a typed parent matched, and how prominent the "
            "place is. Absent in browse mode."
        ),
    )


class CustomAreaModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    user_id: str
    name: str
    geometries: List
    properties: Optional[dict] = None
    upload_batch_id: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime


class UserAoiModel(BaseModel):
    """One of the user's areas: a custom area they own or a reference area
    they saved. Geometry is read separately, from
    ``GET /api/geometry/{source}/{src_id}``."""

    id: UUID = Field(..., description="The user AOI's id")
    relationship: AoiRelationship
    name: str = Field(
        ..., description="The user's label, else the area's own name"
    )
    source: str
    src_id: Union[int, str]
    subtype: str
    bbox: Optional[List[float]] = Field(
        default=None, description="Bounding box as [west, south, east, north]"
    )
    created_at: datetime = Field(
        ..., description="When the area was added to the user's areas"
    )


class UserAoiCreate(BaseModel):
    """A source area to save to the user's areas, by its address."""

    source: str = Field(..., description="gadm, kba, wdpa, landmark, ...")
    src_id: Union[int, str]
    name: Optional[str] = Field(
        default=None,
        description="The user's label; omit to use the area's name",
    )


class UserAoiRename(BaseModel):
    name: str


class CustomAreaCreate(BaseModel):
    name: str
    geometries: List[Polygon]


class UploadedAreaSummary(BaseModel):
    id: UUID
    name: str
    repaired: bool  # The file's shape was invalid; the stored one is fixed.
    area_km2: float  # Geodesic area of the stored shape.


class UploadFormatInfo(BaseModel):
    label: str
    extensions: List[str]  # Lowercase, with the dot: [".geojson", ".json"].
    note: str  # Where names come from and which coordinates are accepted.


class UploadRequirements(BaseModel):
    """The rules the upload enforces, for the frontend to show."""

    formats: List[UploadFormatInfo]
    max_file_bytes: int
    max_uncompressed_bytes: int  # For a zipped shapefile, once unzipped.
    max_areas: int
    max_area_km2: float
    min_area_km2: Optional[float]  # null: there is no minimum.
    buffer: None  # null until buffering arrives (PZB-1620).
    name_fallback: str  # How a feature with no name is named.


class CustomAreaUploadResponse(BaseModel):
    """The result of a file upload. Refetch the list endpoint for full rows."""

    upload_batch_id: UUID
    areas: List[UploadedAreaSummary]


class ViewportContext(BaseModel):
    """The map's current extent, as reported by the frontend."""

    model_config = ConfigDict(extra="allow")
    bbox: Optional[List[float]] = None  # [minx, miny, maxx, maxy]
    zoom: Optional[float] = None


class VisibleLayerContext(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: Optional[str] = None
    name: Optional[str] = None


class VisibleAoiContext(BaseModel):
    model_config = ConfigDict(extra="allow")
    source: Optional[str] = None
    src_id: Optional[str] = None
    name: Optional[str] = None


class VisibleImageryContext(BaseModel):
    """An imagery capture on the map, with the browser's scene search result
    (see src/agent/imagery_view_status.py)."""

    model_config = ConfigDict(extra="allow")
    imagery_id: Optional[str] = None  # the recipe token (mosaic_id)
    provider: Optional[str] = None
    status: Optional[str] = None
    aoi_names: Optional[List[str]] = None
    target_date: Optional[str] = None
    window_days: Optional[int] = None
    max_cloud_cover: Optional[int] = None
    item_count: Optional[int] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class ViewContext(BaseModel):
    """Ambient frontend view state — what the user is currently looking at.

    Unlike ui_context (deliberate actions), this is reference material the
    agent consults on demand via the inspect_view_context tool; it is NOT
    turned into a message or eagerly merged into the agent's selections.

    Typed for the keys `inspect_view_context` understands (see its
    `_KNOWN_KEYS`), but every field is optional and `extra="allow"` lets
    unrecognized keys — a new field the frontend has started sending ahead
    of backend support, or one this model hasn't caught up with yet — pass
    through untouched rather than fail validation. `inspect_view_context`
    dumps anything it doesn't recognize verbatim under "Other", so nothing
    is lost either way. See docs/view-context-pages.md.
    """

    model_config = ConfigDict(extra="allow")

    page: Optional[str] = None  # known values: "map" | "dashboard"
    viewport: Optional[ViewportContext] = None
    visible_layers: Optional[List[VisibleLayerContext]] = None
    visible_aois: Optional[List[VisibleAoiContext]] = None
    # Entries may be bare insight ids or {"id": ...} dicts.
    visible_insights: Optional[List[Union[str, dict]]] = None
    # Set on the dashboard page, alongside dashboard_name.
    dashboard_id: Optional[str] = None
    dashboard_name: Optional[str] = None
    # Imagery captures on the map and their scene search results.
    visible_imagery: Optional[List[VisibleImageryContext]] = None


class ChatRequest(BaseModel):
    query: str = Field(..., description="The query")
    user_persona: Optional[str] = Field(None, description="The user persona")

    # UI Context - can include multiple selections
    ui_context: Optional[dict] = (
        None  # {"aoi_selected": {...}, "dataset_selected": {...}, "daterange_selected": {...}}; a slot sent as null clears that selection
    )

    view_context: Optional[ViewContext] = Field(
        None,
        description="Ambient frontend view state (page, viewport, visible layers/AOIs)",
    )

    # Pure UI actions - no query
    ui_action_only: Optional[bool] = False

    # Feature flag: selects the agent tool profile for this request.
    ff: Optional[str] = Field(
        None,
        max_length=64,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
        description="Feature flag selecting the agent profile (slug: lowercase, digits, hyphens)",
    )

    # Chat info
    thread_id: Optional[str] = Field(None, description="The thread ID")
    metadata: Optional[dict] = Field(None, description="The metadata")
    session_id: Optional[str] = Field(None, description="The session ID")
    user_id: Optional[str] = Field(None, description="The user ID")
    tags: Optional[list] = Field(None, description="The tags")


class RatingCreateRequest(BaseModel):
    trace_id: str
    rating: int
    comment: Optional[str] = None

    @field_validator("rating")
    def validate_rating(cls, v):
        if v not in [-1, 1]:
            raise ValueError(
                "Rating must be either 1 (thumbs up) or -1 (thumbs down)"
            )
        return v


class RatingModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    user_id: str
    thread_id: str
    trace_id: str
    rating: int
    comment: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ThreadUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, description="The name of the thread")
    is_public: Optional[bool] = Field(
        None,
        description="Whether the thread is publicly accessible. True = anyone can view without auth, False = owner only",
    )


class ThreadStateResponse(BaseModel):
    """Response model for thread state endpoint."""

    thread_id: str
    state: str = Field(
        ..., description="JSON serialized agent state for the thread"
    )


class CodeActPartResponse(BaseModel):
    type: str
    content: str


class InsightChartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    position: int
    title: str
    chart_type: str
    x_axis: str
    y_axis: str
    color_field: str
    stack_field: str
    group_field: str
    series_fields: List[str]
    chart_data: List[dict]
    dataset_id: Optional[int] = None
    color_map: Dict[str, str] = {}
    series_color: Optional[str] = None
    divergent_colors: Optional[Dict[str, str]] = None


class AnalysisArea(BaseModel):
    """One area of a data pull.

    ``source`` and ``src_id`` identify the area together, never the name.
    Both are null when the pull did not record them (older pulls kept
    names only).
    """

    name: str
    source: Optional[str]
    src_id: Optional[str]


class AnalysisInput(BaseModel):
    """The inputs of one data pull that an insight was computed from.

    Absence convention: every field is always present, and a nullable field
    is an explicit ``null``, never omitted. A list of these is ``null`` when
    the inputs were not recorded (the insight was saved before its pulls
    were linked exactly, or its analysis read no pull), and never ``[]``.

    ``canopy_cover`` is the threshold the pull sent to the analytics API
    (the dataset default when none was selected), or ``null`` for a dataset
    that takes none or a pull stored before the threshold was.
    """

    areas: List[AnalysisArea]
    dataset_id: Optional[int]
    dataset_name: str
    pulled_start_date: str = Field(
        description=(
            "Start of the data pull, as an ISO date. It can be earlier than "
            "the period the chart shows."
        )
    )
    pulled_end_date: str = Field(
        description=(
            "End of the data pull, as an ISO date. It can be later than the "
            "period the chart shows."
        )
    )
    canopy_cover: Optional[int]
    context_layer: Optional[str]


class InsightResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: Optional[str] = None
    thread_id: Optional[str] = None
    insight_text: str
    follow_up_suggestions: List[str]
    statistics_ids: List[str] = []
    # One entry per pull the insight was computed from, in pull order.
    # Always present: null when the inputs were not recorded, never [] (see
    # AnalysisInput). No default, so every response must state it.
    analysis_inputs: Optional[
        Annotated[List[AnalysisInput], Field(min_length=1)]
    ]
    charts: List[InsightChartResponse]
    codeact_parts: List[CodeActPartResponse]
    is_public: bool
    created_at: datetime


class InsightPublicToggleRequest(BaseModel):
    is_public: bool


class JobResourceResponse(BaseModel):
    id: UUID
    resource_url: str = Field(
        description="URL of the created resource, e.g. `/api/insights/{id}`."
    )
    status: str = Field(description="Always `completed`.")
    created_at: datetime


class JobResponse(BaseModel):
    id: UUID
    type: str = Field(description="Job type, e.g. `analysis`.")
    status: str = Field(
        description=(
            "Current job status: `pending`, `running`, `completed`, or "
            "`failed`. While `pending` or `running`, poll again after the "
            "number of seconds in the `Retry-After` response header."
        )
    )
    thread_id: Optional[str] = Field(
        default=None,
        description="Agent thread the results were written into, if provided.",
    )
    resources: List[JobResourceResponse] = Field(
        default=[],
        description=(
            "Resources created by the job. Empty until the job completes. "
            "Follow each `resource_url` to retrieve the result."
        ),
    )
    created_at: datetime


class AreaOfInterest(BaseModel):
    source: str = Field(
        description=(
            "Data source of the area, e.g. `gadm`, `custom`, `wdpa`, "
            "`kba`, `landmark`, or a concession type such as `oil_palm`."
        )
    )
    src_id: str = Field(
        description="Source-specific identifier, e.g. `BRA` or a UUID."
    )
    subtype: str = Field(
        description=(
            "Administrative level or area category, e.g. `country`, "
            "`state-province`, `custom-area`."
        )
    )


class AnalyzeRequest(BaseModel):
    aois: List[AreaOfInterest] = Field(
        min_length=1,
        description="One or more areas of interest to analyse.",
    )
    dataset_id: int = Field(description="ID of the dataset to query.")
    start_date: date = Field(
        description="Start of the date range (YYYY-MM-DD)."
    )
    end_date: date = Field(description="End of the date range (YYYY-MM-DD).")
    context_layer: Optional[str] = Field(
        default=None,
        description=(
            "Context layer of the dataset, e.g. `primary_forest`. Only the "
            "datasets with context layers in the catalog use it."
        ),
    )
    canopy_cover: Optional[int] = Field(
        default=None,
        description=(
            "Minimum canopy cover in percent, for the datasets with a "
            "`canopy_cover` parameter. The default is 30, or 10 with the "
            "`natural_forest` context layer."
        ),
    )
    thread_id: Optional[str] = Field(
        default=None,
        description=(
            "Agent thread ID. When provided, the results are written into "
            "the agent state for that thread so follow-up chat messages can "
            "reference the data without re-fetching."
        ),
    )


class DashboardAoi(AreaOfInterest):
    """An AOI reference on a dashboard: canonical address plus display name."""

    name: str = Field(description="Display name of the area, e.g. `Paraná`.")


class DashboardCreateRequest(BaseModel):
    name: Optional[str] = Field(
        default=None,
        description="Dashboard name; defaults to the first AOI's name.",
    )
    description: Optional[str] = None
    # min/max length 1 is the MVP single-area constraint — the schema supports
    # multiple areas (portfolios); lift later by raising max_length.
    aois: List[DashboardAoi] = Field(min_length=1, max_length=1)


class DashboardUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class DashboardPublicToggleRequest(BaseModel):
    is_public: bool


# A section heading is a short label, not prose — capped so the agent and
# the UI cannot write an essay into it.
SECTION_TITLE_MAX_LENGTH = 100


class DashboardSectionCreateRequest(BaseModel):
    title: str = Field(
        min_length=1,
        max_length=SECTION_TITLE_MAX_LENGTH,
        description="Section heading, e.g. `Deforestation`.",
    )
    description: Optional[str] = Field(
        default=None,
        description="What the section is for — its intent, in one or two lines.",
    )
    position: Optional[int] = Field(
        default=None,
        description="Order among the dashboard's sections; default: appended last.",
    )


class DashboardSectionUpdateRequest(BaseModel):
    title: Optional[str] = Field(
        default=None, min_length=1, max_length=SECTION_TITLE_MAX_LENGTH
    )
    # Explicit null clears the description; omitting the field leaves it.
    description: Optional[str] = None
    position: Optional[int] = None


_WIDGET_TYPES = ("insight", "map", "text", "alerts", "fire_alerts")
# The live alert lists. They share one config shape; the type says which
# list the frontend fetches.
_ALERTS_WIDGET_TYPES = ("alerts", "fire_alerts")
# The longest integrated alerts period: an alerts widget's `days` and one
# alerts list request.
ALERTS_MAX_DAYS = 365
_ALERTS_AOI_KEYS = ("source", "src_id", "subtype")
# Who wrote a text widget, for the frontend's caption: an analysis template's
# fixed note or the dashboard owner. Absent means the agent wrote it.
TEXT_WIDGET_SOURCES = ("template", "user")


class DashboardWidgetCreateRequest(BaseModel):
    widget_type: str = Field(
        description=(
            "Widget kind: `insight`, `map`, `text`, `alerts` or `fire_alerts`."
        ),
    )
    insight_id: Optional[UUID] = Field(
        default=None,
        description="Insight the widget references; required for `insight` widgets.",
    )
    config: Optional[dict] = Field(
        default=None,
        description=(
            "Widget config. Insight widgets: presentation only — "
            "`default_view` (map|chart|table), optional `title` override. "
            "Map widgets: a self-contained layer snapshot under exactly one "
            "of the keys `dataset` (resolved tile_url, optional `layers` for "
            "a multi-layer dataset's independently-toggleable siblings, "
            "context layers, parameters, dates) or `imagery` (a Planet "
            "`tile_url`, or the Sentinel-2 recipe token in `mosaic_id`); "
            "optional `viewport` override — by "
            "default map widgets render fitted to the dashboard's area. "
            "Text widgets: `text` (markdown string) and an optional "
            "`source`: `template` for an analysis template's fixed note, "
            "`user` for a note the owner wrote; absent means the agent "
            "wrote it. "
            "Alerts widgets (a live list of integrated alert days next to "
            "their map): `alerts` with `aoi` (`source`, `src_id`, "
            "`subtype`, optional `name`) and `days`, the period length; "
            "and `dataset`, the integrated alerts layer snapshot as for a "
            "map widget. Fire alerts widgets (a live list of VIIRS fire "
            "alert days next to their map): the same config, with the fire "
            "alerts layer snapshot."
        ),
    )
    position: Optional[int] = Field(
        default=None,
        description=(
            "Order within the widget's container — its section, or the "
            "ungrouped top-level list. Default: appended last."
        ),
    )
    section_id: Optional[UUID] = Field(
        default=None,
        description=(
            "Section to group the widget under; omit for an ungrouped "
            "top-level widget."
        ),
    )

    @field_validator("widget_type")
    def validate_widget_type(cls, v):
        if v not in _WIDGET_TYPES:
            raise ValueError(
                f"widget_type must be one of {', '.join(_WIDGET_TYPES)}"
            )
        return v

    @model_validator(mode="after")
    def validate_map_config(self) -> "DashboardWidgetCreateRequest":
        """Map widgets need a renderable layer snapshot in config.

        Only the discriminator and what the layer renders from are checked
        (a tile_url; for Sentinel-2 imagery the mosaic_id) — the
        remaining snapshot keys may evolve without a schema change here.
        """
        if self.widget_type != "map":
            return self
        config = self.config or {}
        kinds = [k for k in ("dataset", "imagery") if k in config]
        if len(kinds) != 1:
            raise ValueError(
                "map widgets require a config with exactly one of "
                "'dataset' or 'imagery'"
            )
        layer = config[kinds[0]]
        if kinds[0] == "imagery":
            if not is_renderable_imagery(layer):
                raise ValueError(
                    "map widget imagery config requires a tile_url, or "
                    "a Sentinel-2 mosaic_id"
                )
        elif not isinstance(layer, dict) or not layer.get("tile_url"):
            raise ValueError(
                f"map widget {kinds[0]} config requires a tile_url"
            )
        return self

    @model_validator(mode="after")
    def validate_alerts_config(self) -> "DashboardWidgetCreateRequest":
        """Alerts widgets carry the area and the period length the frontend
        asks the alerts list for, and the layer snapshot of their map.

        Only those are checked. The snapshot keys may evolve, as for map
        widgets, and the area's `name` is display only.
        """
        if self.widget_type not in _ALERTS_WIDGET_TYPES:
            return self
        config = self.config or {}
        alerts = config.get("alerts")
        aoi = alerts.get("aoi") if isinstance(alerts, dict) else None
        if not isinstance(aoi, dict) or not all(
            isinstance(aoi.get(key), str) and aoi[key]
            for key in _ALERTS_AOI_KEYS
        ):
            raise ValueError(
                "alerts widgets require config.alerts.aoi with "
                + ", ".join(_ALERTS_AOI_KEYS)
            )
        days = alerts.get("days") if isinstance(alerts, dict) else None
        # A JSON true is a bool, which is an int subclass: not a period.
        if type(days) is not int or not 1 <= days <= ALERTS_MAX_DAYS:
            raise ValueError(
                "alerts widgets require config.alerts.days from 1 to "
                f"{ALERTS_MAX_DAYS}"
            )
        dataset = config.get("dataset")
        if not isinstance(dataset, dict) or not dataset.get("tile_url"):
            raise ValueError(
                "alerts widgets require a config.dataset with a tile_url"
            )
        return self

    @model_validator(mode="after")
    def validate_text_config(self) -> "DashboardWidgetCreateRequest":
        """Text widgets carry their markdown body in config.text."""
        if self.widget_type != "text":
            return self
        config = self.config or {}
        if not isinstance(config.get("text"), str):
            raise ValueError(
                "text widgets require a config with a 'text' string"
            )
        if "source" in config and config["source"] not in TEXT_WIDGET_SOURCES:
            raise ValueError(
                "a text widget's config.source must be one of "
                + ", ".join(TEXT_WIDGET_SOURCES)
            )
        return self


class DashboardWidgetUpdateRequest(BaseModel):
    position: Optional[int] = None
    config: Optional[dict] = None
    # Three-valued: omit to leave the grouping alone, pass a section id to
    # move the widget into it, pass null to move it back to the top level.
    # The router reads `model_fields_set` to tell the last two apart.
    section_id: Optional[UUID] = None


class DashboardAoiResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source: str
    src_id: str
    subtype: str
    name: str
    position: int


class DashboardSectionTemplate(BaseModel):
    name: str = Field(description="Name of the analysis template.")
    args: Dict[str, Any] = Field(
        description="The template arguments, with the defaults filled in."
    )
    start_date: date
    end_date: date
    built_at: datetime


class DashboardSectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    description: Optional[str] = None
    position: int
    template: Optional[DashboardSectionTemplate] = Field(
        default=None,
        description=(
            "How an analysis template built the section; null for a "
            "section composed by hand or by the agent. The section stays "
            "editable, so this tells how it started, not what it contains."
        ),
    )
    created_at: datetime


class DashboardWidgetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    position: int
    # None for an ungrouped widget rendered at the dashboard's top level.
    section_id: Optional[UUID] = None
    widget_type: str
    insight_id: Optional[UUID] = None
    config: dict
    created_at: datetime
    # Expanded insight payload (same shape the insights endpoints return) so
    # the frontend renders widgets like insights. Populated on the single-
    # dashboard endpoint; None when the insight is not visible to the viewer.
    insight: Optional[InsightResponse] = None


class DashboardSubscriptionEligibility(BaseModel):
    """Whether the dashboard has a widget each dataset's email needs."""

    integrated_alerts: bool = False
    viirs: bool = False


class DashboardDatasetSubscription(BaseModel):
    # Empty when nothing is on.
    channels: List[SubscriptionChannel] = []


class DashboardResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: str
    name: str
    description: Optional[str] = None
    is_public: bool
    # Whether the owner can subscribe to notification emails: the dashboard
    # has an integrated alerts widget.
    eligible_for_subscription: bool = False
    # The same, per dataset. `eligible_for_subscription` is its
    # `integrated_alerts` and stays for older readers.
    eligibility: DashboardSubscriptionEligibility = Field(
        default_factory=DashboardSubscriptionEligibility
    )
    created_at: datetime
    updated_at: datetime
    aois: List[DashboardAoiResponse] = []
    # Sections in render order. Widgets carry the back-reference
    # (`section_id`); ungrouped widgets render above the first section.
    sections: List[DashboardSectionResponse] = []
    widgets: List[DashboardWidgetResponse] = []
    # The subscribed channels, per dataset. Only the owner and superusers
    # get this; for anyone else the key is left out.
    subscriptions: Optional[Dict[Dataset, DashboardDatasetSubscription]] = (
        Field(default=None, exclude_if=lambda value: value is None)
    )


class DashboardSubscriptionsRequest(BaseModel):
    """The channels to subscribe to for each listed dataset. An empty list
    unsubscribes from them all."""

    datasets: List[Dataset] = Field(min_length=1)
    channels: List[SubscriptionChannel]


class BulkSubscriptionsRequest(BaseModel):
    """Dashboards to subscribe to a channel: `dashboard_ids` for integrated
    alerts, or `datasets` to name the dashboards of each dataset, as
    `DELETE /api/subscriptions` listed them."""

    channel: SubscriptionChannel
    dashboard_ids: Optional[List[UUID]] = Field(default=None, min_length=1)
    datasets: Optional[Dict[Dataset, List[UUID]]] = Field(
        default=None, min_length=1
    )

    @model_validator(mode="after")
    def _one_of_dashboards_or_datasets(self):
        if (self.dashboard_ids is None) == (self.datasets is None):
            raise ValueError("Send either dashboard_ids or datasets")
        return self


class BulkSubscriptionsResponse(BaseModel):
    dashboard_ids: List[UUID] = Field(
        description="The dashboards whose subscription changed, for any "
        "dataset."
    )
    datasets: Dict[Dataset, List[UUID]] = Field(
        default_factory=dict,
        description="The same dashboards per dataset, to send back to "
        "restore exactly them.",
    )
    skipped: List[UUID] = Field(
        default_factory=list,
        description="Requested dashboards that are not the user's or not "
        "eligible for subscription, for at least one requested dataset.",
    )


class AnalysisTemplateResponse(BaseModel):
    name: str = Field(description="Template name, e.g. `nrt-monitoring`.")
    label: str = Field(description="Display name in the user's language.")
    args_schema: Dict[str, Any] = Field(
        description=(
            "JSON schema of the `args` that the template takes, with the "
            "defaults and the limits of each argument."
        )
    )
    widgets: List[str] = Field(
        description=(
            "Widget kinds, in order: `chart`, `natural_forest_loss` (a "
            "chart), `layer`, `alerts` (the live alerts list and its map), "
            "`imagery` or `text` (a fixed note)."
        )
    )


class SectionFromTemplateRequest(BaseModel):
    template: str = Field(description="Name of the analysis template.")
    args: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "The template arguments. They must agree with the template's "
            "`args_schema`. A missing argument gets its default."
        ),
    )


class SectionFromTemplateResponse(BaseModel):
    section_id: UUID
    widget_ids: List[UUID]
    warnings: List[str] = Field(
        default=[],
        description=("Optional widgets that failed and were left out."),
    )
    dashboard: DashboardResponse


class DashboardPublicToggleResponse(DashboardResponse):
    publicized_insight_ids: List[UUID] = Field(
        default=[],
        description=(
            "Insights flipped to public because this dashboard was published."
        ),
    )


class DashboardAlertsSummaryRequest(BaseModel):
    dashboard_ids: List[UUID] = Field(min_length=1, max_length=50)
    start_date: Optional[date] = Field(
        default=None,
        description=(
            "Send with end_date, or neither. Defaults to six days before "
            "the latest alert date."
        ),
    )
    end_date: Optional[date] = Field(
        default=None,
        description=(
            "Send with start_date, or neither. Defaults to the latest alert "
            "date."
        ),
    )


class DashboardAlertsResponse(BaseModel):
    integrated_alerts: Optional[float] = Field(
        description=(
            "High and highest confidence alert area in hectares; null when "
            "it could not be fetched or read."
        )
    )
    errors: Dict[str, str] = Field(
        default={}, description="Why an alert type could not be fetched."
    )


class DashboardAlertsSummaryResponse(BaseModel):
    start_date: date
    end_date: date
    dashboards: Dict[UUID, DashboardAlertsResponse] = Field(
        description=(
            "Dashboards the user may see that have an integrated alerts chart "
            "and a GADM country, state-province or district-county AOI, or "
            "a custom area AOI."
        )
    )


class DashboardFireAlertsSummaryRequest(BaseModel):
    dashboard_ids: List[UUID] = Field(min_length=1, max_length=50)


class DashboardFireAlertsResponse(BaseModel):
    fire_alerts: Optional[int] = Field(
        description=(
            "High and nominal confidence fire alerts in the period; null "
            "when they could not be fetched."
        )
    )
    errors: Dict[str, str] = Field(
        default={}, description="Why the fire alerts could not be fetched."
    )


class DashboardFireAlertsSummaryResponse(BaseModel):
    start_date: Optional[date] = Field(
        description=(
            "The 7 days the fire alerts are counted over, ending on the "
            "latest fire alert date; null when none were counted."
        )
    )
    end_date: Optional[date]
    dashboards: Dict[UUID, DashboardFireAlertsResponse] = Field(
        description=(
            "Dashboards the user may see that have a fire alerts chart or "
            "map and a GADM country, state-province or district-county AOI, "
            "or a custom area AOI."
        )
    )


# The land classes the integrated alerts list can be restricted to: the
# analytics API's land_filter.
AlertsLandFilter = Literal["natural_lands", "natural_forests"]


class AlertsListRequest(BaseModel):
    source: str = Field(
        min_length=1,
        max_length=64,
        description="Data source of the area, e.g. `gadm`, `kba`, `custom`.",
    )
    src_id: str = Field(
        min_length=1,
        max_length=128,
        description="Source-specific id of the area, e.g. `BRA.16.137_2`.",
    )
    subtype: str = Field(
        min_length=1,
        max_length=64,
        description=(
            "Area subtype, e.g. `district-county`. Admin areas below "
            "district-county are not supported."
        ),
    )
    start_date: Optional[date] = Field(
        default=None,
        description="Defaults to 30 days before the end date.",
    )
    end_date: Optional[date] = Field(
        default=None,
        description=(
            "Defaults to the latest alert date in the dataset, or today "
            "when that date cannot be read; a later date is capped at today."
        ),
    )
    land_filter: Optional[AlertsLandFilter] = Field(
        default=None,
        description=(
            "Only alerts on `natural_lands` (SBTN Natural Lands Map, 2020) "
            "or `natural_forests` (its natural forest classes). Absent or "
            "null: alerts on all land."
        ),
    )


class AlertsWeekResponse(BaseModel):
    start_date: date
    end_date: date


class DailyAlertResponse(BaseModel):
    alert_date: date
    high_ha: float = Field(description="High confidence alert area.")
    highest_ha: float = Field(description="Highest confidence alert area.")
    total_ha: float = Field(description="High plus highest.")
    new: bool = Field(description="The day is in `new_week`.")


class AlertsListResponse(BaseModel):
    data_to: Optional[date] = Field(
        description=(
            "The area's latest alert date in the period, of any confidence "
            "(low included); null when there is none."
        )
    )
    latest_alert_date: Optional[date] = Field(
        description=(
            "The latest alert date in the whole dataset, which the default "
            "period and `new_week` end on; null when it could not be read, "
            "and they then count from today."
        )
    )
    start_date: date = Field(
        description="Start of the period, clamped to the data."
    )
    end_date: date = Field(
        description="End of the period, clamped to the data and to today."
    )
    new_week: AlertsWeekResponse = Field(
        description=(
            "The 7 days ending on `latest_alert_date`, as the dashboards "
            "alerts summary counts them; the latest full Sunday-to-Saturday "
            "week when that date is null."
        )
    )
    total_area_ha: float = Field(
        description="High and highest confidence alert area in the period."
    )
    rows: List[DailyAlertResponse] = Field(
        description=(
            "One row per day with high or highest confidence alerts, "
            "newest first. Low confidence alerts are left out."
        )
    )


class FireAlertsListRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(
        min_length=1,
        max_length=64,
        description=(
            "Data source of the area: `gadm`, `wdpa`, `kba`, `landmark` or "
            "`custom`."
        ),
    )
    src_id: str = Field(
        min_length=1,
        max_length=128,
        description="Source-specific id of the area, e.g. `BRA.16.137_2`.",
    )
    subtype: str = Field(
        min_length=1,
        max_length=64,
        description=(
            "Area subtype: `country`, `state-province`, `district-county`, "
            "`municipality`, `locality`, `neighbourhood`, `protected-area`, "
            "`key-biodiversity-area`, "
            "`indigenous-and-community-land` or `custom-area`."
        ),
    )
    start_date: Optional[date] = Field(
        default=None,
        description=(
            "Defaults to 13 days before the end date; an earlier date than "
            "the data keeps (365 days) is raised to its first day."
        ),
    )
    end_date: Optional[date] = Field(
        default=None,
        description=(
            "Defaults to the latest alert date in the data; a later date is "
            "lowered to it."
        ),
    )


class FireAlertsDayResponse(BaseModel):
    alert_date: date
    low: int = Field(description="Low confidence fire alerts.")
    nominal: int = Field(description="Nominal confidence fire alerts.")
    high: int = Field(description="High confidence fire alerts.")
    total: int = Field(description="Fire alerts of every confidence.")


class FireAlertsListResponse(BaseModel):
    data_to: Optional[date] = Field(
        description=(
            "The area's latest day with fire alerts in the period; null "
            "when there is none."
        )
    )
    latest_alert_date: date = Field(
        description=(
            "The latest alert date in the data, which the default period "
            "ends on."
        )
    )
    start_date: date = Field(
        description="Start of the period, clamped to the data."
    )
    end_date: date = Field(
        description=(
            "End of the period, clamped to the latest alert date in the data."
        )
    )
    total_alert_count: int = Field(
        description="Fire alerts of every confidence in the period."
    )
    rows: List[FireAlertsDayResponse] = Field(
        description=(
            "Every day of the period, newest first; a day without fire "
            "alerts has zero counts."
        )
    )


class DatasetPaletteCategoryResponse(BaseModel):
    slug: str
    label_en: str
    color: str


class DatasetDivergentColorsResponse(BaseModel):
    positive: str
    negative: str


class DatasetPaletteResponse(BaseModel):
    dataset_id: int
    dataset_name: str
    categories: List[DatasetPaletteCategoryResponse] = []
    series_color: Optional[str] = None
    divergent_colors: Optional[DatasetDivergentColorsResponse] = None
    legend_categories: bool = True


class DatasetCatalogResponse(BaseModel):
    datasets: List[DatasetPaletteResponse]


# A resolve request is capped so one call cannot ask for unbounded work. The
# frontend sends the layers of one map, far below this.
MAX_LAYER_REFS_PER_RESOLVE = 50


class LayerRegistryResponse(BaseModel):
    layers: List[LayerRegistryEntry]


class LayerResolveRequest(BaseModel):
    layers: List[LayerRef] = Field(max_length=MAX_LAYER_REFS_PER_RESOLVE)


class LayerResolveResponse(BaseModel):
    # One result for each requested reference, in the request order.
    layers: List[Union[ResolvedLayer, UnresolvedLayer]]
