from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, timezone
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    ARRAY,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PostgresUUID
from sqlalchemy.orm import declarative_base, relationship

from src.api.services.subscription import Dataset, SubscriptionChannel

# Add Any declaration so mypy knows Base is a class.
Base: Any = declarative_base()


class UserType(str, enum.Enum):
    ADMIN = "admin"
    REGULAR = "regular"
    MACHINE = "machine"
    PRO = "pro"
    SUPERUSER = "superuser"


class UserOrm(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, unique=True, nullable=False)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(
        DateTime, nullable=False, default=datetime.now, onupdate=datetime.now
    )
    user_type = Column(String, nullable=False, default=UserType.REGULAR.value)

    # New profile fields - Basic
    first_name = Column(String, nullable=True)
    last_name = Column(
        String, nullable=True
    )  # Made nullable since existing users won't have this
    profile_description = Column(String, nullable=True)

    # New profile fields - Detailed
    sector_code = Column(String, nullable=True)
    role_code = Column(String, nullable=True)
    job_title = Column(String, nullable=True)
    company_organization = Column(String, nullable=True)
    country_code = Column(String, nullable=True)
    preferred_language_code = Column(String, nullable=True)
    gis_expertise_level = Column(String, nullable=True)
    areas_of_interest = Column(String, nullable=True)
    topics = Column(
        String, nullable=True
    )  # JSON array of selected topic codes
    receive_news_emails = Column(Boolean, nullable=False, default=False)
    help_test_features = Column(Boolean, nullable=False, default=False)
    has_profile = Column(Boolean, nullable=False, default=False)

    # Terms acceptance; see UserModel.terms_accepted.
    terms_accepted_at = Column(DateTime(timezone=True), nullable=True)
    terms_version = Column(String, nullable=True)

    # Signup origin, written once by the first login (see migration
    # 9f91079f0670 and _get_or_create_user).
    first_seen_at = Column(DateTime(timezone=True), nullable=True)
    rw_apps = Column(ARRAY(String), nullable=True)

    # Machine user fields
    machine_description = Column(String, nullable=True)

    threads = relationship("ThreadOrm", back_populates="user")
    custom_areas = relationship("CustomAreaOrm", back_populates="user")
    ratings = relationship("RatingOrm", back_populates="user")
    machine_user_keys = relationship(
        "MachineUserKeyOrm", back_populates="user"
    )
    user_aois = relationship("UserAoiOrm", back_populates="user")


class ThreadOrm(Base):
    __tablename__ = "threads"

    id = Column(String, primary_key=True, unique=True, nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    agent_id = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
    )
    name = Column(String, nullable=False, default="Unnamed Thread")
    is_public = Column(Boolean, nullable=False, default=False)
    user = relationship(
        "UserOrm", back_populates="threads", foreign_keys=[user_id]
    )
    ratings = relationship("RatingOrm", back_populates="thread")


class RatingOrm(Base):
    __tablename__ = "ratings"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "thread_id",
            "trace_id",
            name="uq_user_thread_trace_rating",
        ),
    )

    id = Column(String, primary_key=True, unique=True, nullable=False)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    thread_id = Column(String, ForeignKey("threads.id"), nullable=False)
    trace_id = Column(String, nullable=False)
    rating = Column(Integer, nullable=False)
    comment = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
    )
    user = relationship(
        "UserOrm", back_populates="ratings", foreign_keys=[user_id]
    )
    thread = relationship(
        "ThreadOrm", back_populates="ratings", foreign_keys=[thread_id]
    )


class DailyUsageOrm(Base):
    __tablename__ = "daily_usage"

    id = Column(String, primary_key=True, unique=True, nullable=False)
    date = Column(Date, nullable=False, primary_key=True, default=date.today())
    usage_count = Column(Integer, nullable=False, default=0)
    ip_address = Column(String, nullable=True)


class CustomAreaOrm(Base):
    __tablename__ = "custom_areas"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    geometries = Column(JSONB, nullable=False)
    properties = Column(JSONB, nullable=True)
    upload_batch_id = Column(PostgresUUID, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
    )

    user = relationship("UserOrm", back_populates="custom_areas")


class AoiRelationship(str, enum.Enum):
    """A user's relationship to an AOI in ``user_aois``.

    ``owner`` may edit the AOI; ``saved`` is read-only. Having any row means the
    AOI is in the user's list. Shared/collaborator relationships will be added
    when those use-cases are built.
    """

    OWNER = "owner"
    SAVED = "saved"


class AoiOrm(Base):
    """Unified AOI table: one row per live ``(source, source_id)``.

    Holds every kind of area -- reference sources (gadm/kba/wdpa/landmark) and
    custom drawn areas -- addressed by a stable UUID ``id`` and by the logical
    ``(source, source_id)`` key.

    The ``geometry`` column is mapped only so that ``create_all`` builds it. The
    test database comes from this metadata, and the custom-area mirror
    (``src/api/services/aoi_sync.py``) must write geometry under test. No code
    reads the column through the ORM. Every geometry read and write uses raw SQL
    (``src/shared/geocoding_helpers.py``, ``src/shared/aoi_geometry.py``).

    Of the indexes in the migrations, this model declares only the partial
    unique index (a correctness constraint and the upsert target). The
    others exist for performance and stay in the migrations:
    ``ceea2a027738`` creates the tables and the first set, ``d4a1c7b93e02``
    adds the browse and subregion-lookup indexes, and ``5b7e2c9a1f40`` adds
    the search indexes.

    ``leaf``, ``leaf_norm``, ``designation``, ``search_tsv`` and ``name_tsv`` are the search
    columns. ``build-aois`` and the custom-area mirror fill them with the
    fragments in :mod:`src.shared.aoi_search_sql`; ``docs/aoi-full-text-search.md``
    describes how search reads them.
    """

    __tablename__ = "aois"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    source = Column(String, nullable=False)
    source_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    subtype = Column(String, nullable=False)
    # Search columns. `leaf` is the place's own name, `leaf_norm` its
    # lowercase unaccented form, `designation` the kind of site a source
    # names it with (WDPA desig_eng, LandMark category; NULL elsewhere),
    # `search_tsv` the weighted tsvector over names, parents and country and
    # `name_tsv` the one over the names and designation only.
    # Nullable: a row is written before its search columns are derived.
    leaf = Column(String, nullable=True)
    leaf_norm = Column(String, nullable=True)
    designation = Column(String, nullable=True)
    search_tsv = Column(TSVECTOR, nullable=True)
    name_tsv = Column(TSVECTOR, nullable=True)
    # spatial_index=False: the migration creates the GiST index, so its name is
    # controlled. geoalchemy2 must not emit its own index here.
    geometry = Column(
        Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False),
        nullable=False,
    )
    # bbox as [west, south, east, north]; precomputed, antimeridian-aware.
    bbox = Column(ARRAY(Float), nullable=True)
    area_km2 = Column(Float, nullable=True)
    iso3 = Column(ARRAY(String), nullable=True)
    admin_level = Column(SmallInteger, nullable=True)
    # Kept in the table but excluded from search via a partial index.
    is_disputed = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Inert today; reserved for future versioning (deprecate-old on update).
    is_deprecated = Column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Provenance / "uploaded_by": set for custom areas, null for reference.
    created_by = Column(String, ForeignKey("users.id"), nullable=True)
    # Arbitrary/source-specific key-values: escape hatch for user-uploaded
    # custom-AOI attributes and source columns that don't map to the typed
    # columns above. Left NULL by build-aois for now; anything we
    # filter/facet/sort on gets promoted to a real column instead.
    properties = Column(JSONB, nullable=True)
    # server_default matches the migration. Raw SQL writes these rows, in
    # build-aois and in the custom-area mirror, and raw SQL gets no ORM default.
    created_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        server_default=text("now()"),
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
        server_default=text("now()"),
    )

    __table_args__ = (
        # One live version for each logical id. The INSERT ... ON CONFLICT in
        # build-aois and in the custom-area mirror uses this index, so the name
        # and the partial predicate must match the migration exactly.
        Index(
            "uq_aois_source_source_id_live",
            "source",
            "source_id",
            unique=True,
            postgresql_where=text("NOT is_deprecated"),
        ),
        # The search indexes (leaf_norm btree, the two GIN vectors) live in
        # the migration only: they serve production plans, and the seeded
        # test tables are too small for the planner to use them.
    )

    user_links = relationship(
        "UserAoiOrm",
        back_populates="aoi",
        cascade="all, delete-orphan",
    )
    names = relationship(
        "AoiNameOrm",
        back_populates="aoi",
        cascade="all, delete-orphan",
    )


class AoiNameOrm(Base):
    """An alternate name a searchable AOI is known by.

    The place's own name is ``aois.leaf``; this table holds the others:
    ``variant`` (GADM VARNAME), ``native`` (GADM NL_NAME, WDPA orig_name),
    ``international`` (KBA IntName) or ``code`` (a country's ISO3). One row
    per spelling per AOI, whatever its kind. ``name_norm`` is the lowercase
    unaccented form that the exact and prefix tiers compare against;
    non-Latin names are stored as they come. Written by raw SQL in
    ``build-aois``; nothing reads the table through the ORM.
    """

    __tablename__ = "aoi_names"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    aoi_id = Column(
        PostgresUUID,
        ForeignKey("aois.id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String, nullable=False)
    name_norm = Column(String, nullable=False)
    kind = Column(String, nullable=False)

    __table_args__ = (
        # The rebuild's ON CONFLICT target; also serves the aoi_id lookup.
        # The name_norm search index lives in the migration only.
        UniqueConstraint("aoi_id", "name_norm", name="uq_aoi_names_aoi_norm"),
    )

    aoi = relationship("AoiOrm", back_populates="names")


class AoiSearchTokenOrm(Base):
    """A distinct lexeme of ``aois.name_tsv``, with the count of names that
    carry it and the hierarchy prior of the best-known one.

    Read only when a query misses: to correct a misspelled word, and to tell
    whether a word can name a place on its own. Rebuilt at the end of
    ``build-aois``.
    """

    __tablename__ = "aoi_search_tokens"

    token = Column(String, primary_key=True)
    ndoc = Column(Integer, nullable=False)
    prominence = Column(Float, nullable=False)
    # The trigram index on token lives in the migration only.


class UserAoiOrm(Base):
    """The relationships between a user and an AOI: owner or saved.

    One join table holds the whole permission model. ``aoi_id`` is a
    single-column foreign key to ``aois.id``, which unified storage makes
    possible. Any row for a user puts the AOI in that user's list.
    ``relationship`` states what the user can do with it.
    """

    __tablename__ = "user_aois"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    aoi_id = Column(
        PostgresUUID,
        ForeignKey("aois.id", ondelete="CASCADE"),
        nullable=False,
    )
    # native_enum=False gives VARCHAR and a CHECK, so create_all needs no
    # Postgres type.
    relationship_type = Column(
        "relationship",
        Enum(
            AoiRelationship,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda e: [m.value for m in e],
            name="aoi_relationship",
        ),
        nullable=False,
    )
    # The label that the user gives the AOI in their list. A null reads as
    # aois.name.
    name = Column(String, nullable=True)
    # server_default matches the migration. Raw SQL inserts the owner links.
    created_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        server_default=text("now()"),
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
        server_default=text("now()"),
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "aoi_id",
            "relationship",
            name="uq_user_aoi_relationship",
        ),
        # Powers custom-visibility semi-join and saved-first sort.
        Index(
            "idx_user_aois_user_rel_aoi",
            "user_id",
            "relationship",
            "aoi_id",
        ),
        Index("idx_user_aois_aoi_id", "aoi_id"),
    )

    user = relationship("UserOrm", back_populates="user_aois")
    aoi = relationship("AoiOrm", back_populates="user_links")


class MachineUserKeyOrm(Base):
    __tablename__ = "machine_user_keys"

    id = Column(
        PostgresUUID,
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    key_name = Column(String, nullable=False)
    key_hash = Column(String, nullable=False)
    key_prefix = Column(String(8), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    last_used_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    scopes = Column(ARRAY(String), nullable=False, server_default="{}")

    user = relationship("UserOrm", back_populates="machine_user_keys")


class StatisticsOrm(Base):
    __tablename__ = "statistics"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    thread_id = Column(String, nullable=True)
    dataset_name = Column(String, nullable=False)
    # Catalog id of the dataset (parallel to dataset_name). Nullable so existing
    # rows stay valid without backfill.
    dataset_id = Column(Integer, nullable=True)
    start_date = Column(String, nullable=False)
    end_date = Column(String, nullable=False)
    source_url = Column(String, nullable=True)
    aoi_names = Column(JSONB, nullable=False, server_default="[]")
    # src_ids of the analysed AOIs, parallel to aoi_names. src_id is only unique
    # per source, so aoi_sources carries the matching source for each entry.
    aoi_ids = Column(JSONB, nullable=False, server_default="[]")
    aoi_sources = Column(JSONB, nullable=False, server_default="[]")
    parameters = Column(JSONB, nullable=True)
    context_layer = Column(String, nullable=True)
    # The threshold (percent) the pull sent; `parameters` keeps meaning what
    # the selection set. NULL for a dataset that takes none and for pulls
    # stored before this column.
    canopy_cover = Column(Integer, nullable=True)
    # aoi_id value of the analytics result -> area name, so a pull loaded by
    # id gets readable chart labels. NULL for pulls stored before the column.
    aoi_id_to_name = Column(JSONB, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class InsightOrm(Base):
    __tablename__ = "insights"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    thread_id = Column(String, nullable=True)
    insight_text = Column(String, nullable=False)
    follow_up_suggestions = Column(JSONB, nullable=False, server_default="[]")
    statistics_ids = Column(JSONB, nullable=False, server_default="[]")
    # Whether statistics_ids lists exactly the pulls the insight was computed
    # from. Insights saved before the links were made exact linked every pull
    # of their thread, so their links cannot be trusted.
    statistics_ids_exact = Column(
        Boolean, nullable=False, server_default=text("false")
    )
    codeact_types = Column(ARRAY(String), nullable=False, server_default="{}")
    codeact_contents = Column(
        ARRAY(String), nullable=False, server_default="{}"
    )

    is_public = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    charts = relationship(
        "InsightChartOrm",
        back_populates="insight",
        cascade="all, delete-orphan",
        order_by="InsightChartOrm.position",
    )


class InsightChartOrm(Base):
    __tablename__ = "insight_charts"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    insight_id = Column(
        PostgresUUID, ForeignKey("insights.id"), nullable=False
    )
    position = Column(Integer, nullable=False, server_default="0")
    title = Column(String, nullable=False)
    chart_type = Column(String, nullable=False)
    x_axis = Column(String, nullable=False, server_default="")
    y_axis = Column(String, nullable=False, server_default="")
    color_field = Column(String, nullable=False, server_default="")
    stack_field = Column(String, nullable=False, server_default="")
    group_field = Column(String, nullable=False, server_default="")
    series_fields = Column(JSONB, nullable=False, server_default="[]")
    chart_data = Column(JSONB, nullable=False)

    # Color registry resolution (phase 2, see docs/insight-chart-colors-plan.md).
    dataset_id = Column(Integer, nullable=True)
    color_map = Column(JSONB, nullable=False, server_default="{}")
    series_color = Column(String, nullable=True)
    divergent_colors = Column(JSONB, nullable=True)

    # The curated view that built the chart and its revision at that time
    # (src/api/services/charts/views.py). Null for a generated chart.
    view_id = Column(String, nullable=True)
    view_revision = Column(Integer, nullable=True)

    insight = relationship("InsightOrm", back_populates="charts")


class DashboardOrm(Base):
    __tablename__ = "dashboards"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    is_public = Column(Boolean, nullable=False, server_default="false")
    # True when the dashboard has an integrated alerts widget, which a
    # notification email subscription needs. The backend updates it whenever the widgets change.
    eligible_for_subscription = Column(
        Boolean, nullable=False, server_default="false"
    )
    # The same for a fires (VIIRS) chart or map and the fires subscription.
    eligible_for_viirs_subscription = Column(
        Boolean, nullable=False, server_default="false"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
    )

    aois = relationship(
        "DashboardAoiOrm",
        back_populates="dashboard",
        cascade="all, delete-orphan",
        order_by="DashboardAoiOrm.position",
    )
    widgets = relationship(
        "DashboardWidgetOrm",
        back_populates="dashboard",
        cascade="all, delete-orphan",
        order_by="DashboardWidgetOrm.position",
    )
    sections = relationship(
        "DashboardSectionOrm",
        back_populates="dashboard",
        cascade="all, delete-orphan",
        order_by="DashboardSectionOrm.position",
    )
    # passive_deletes: the FK's ON DELETE CASCADE clears the rows, so a
    # dashboard delete needn't load them first.
    subscriptions = relationship(
        "SubscriptionOrm",
        back_populates="dashboard",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DashboardAoiOrm(Base):
    """An AOI reference on a dashboard — the canonical (source, src_id,
    subtype) address plus a denormalized display name, never geometry."""

    __tablename__ = "dashboard_aois"
    __table_args__ = (
        UniqueConstraint(
            "dashboard_id",
            "source",
            "src_id",
            name="uq_dashboard_aois_dashboard_source_src_id",
        ),
    )

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    dashboard_id = Column(
        PostgresUUID, ForeignKey("dashboards.id"), nullable=False
    )
    source = Column(String, nullable=False)
    src_id = Column(String, nullable=False)
    subtype = Column(String, nullable=False)
    name = Column(String, nullable=False)
    position = Column(Integer, nullable=False, server_default="0")

    dashboard = relationship("DashboardOrm", back_populates="aois")


class SubscriptionOrm(Base):
    """One channel a dashboard owner subscribed to for one dataset. A row
    means subscribed; unsubscribing deletes the row."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint(
            "dashboard_id",
            "dataset",
            "channel",
            name="uq_subscriptions_dashboard_dataset_channel",
        ),
    )

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    dashboard_id = Column(
        PostgresUUID,
        ForeignKey("dashboards.id", ondelete="CASCADE"),
        nullable=False,
    )
    # The dashboard's own AOI row for now: per dashboard, deleted with it.
    aoi_id = Column(
        PostgresUUID,
        ForeignKey("dashboard_aois.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    dataset = Column(
        Enum(
            Dataset,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda e: [m.value for m in e],
            name="subscription_dataset",
        ),
        nullable=False,
    )
    channel = Column(
        Enum(
            SubscriptionChannel,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda e: [m.value for m in e],
            name="subscription_channel",
        ),
        nullable=False,
    )
    created_at = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        server_default=text("now()"),
    )

    dashboard = relationship("DashboardOrm", back_populates="subscriptions")


class DashboardSectionOrm(Base):
    """A titled group of widgets on a dashboard.

    Sections give a dashboard one level of hierarchy: widgets either belong
    to a section (``DashboardWidgetOrm.section_id``) or sit ungrouped at the
    top level. Deleting a section does not delete its widgets — they fall
    back to ungrouped (``ON DELETE SET NULL``).
    """

    __tablename__ = "dashboard_sections"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    dashboard_id = Column(
        PostgresUUID, ForeignKey("dashboards.id"), nullable=False
    )
    title = Column(String, nullable=False)
    # Free-form intent of the section ("why these widgets belong together"),
    # written by the user or composed by the agent.
    description = Column(String, nullable=True)
    # Order of the section within the dashboard.
    position = Column(Integer, nullable=False, server_default="0")
    # Provenance of a section built by an analysis template: name, args,
    # start_date, end_date, built_at. NULL for a hand-composed section.
    # Informational only; an edited section keeps it.
    template = Column(JSONB, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    dashboard = relationship("DashboardOrm", back_populates="sections")
    widgets = relationship(
        "DashboardWidgetOrm",
        back_populates="section",
        order_by="DashboardWidgetOrm.position",
    )


class DashboardWidgetOrm(Base):
    """One widget on a dashboard. Insight widgets reference an insight and
    carry presentation config only. Map widgets are self-contained: their
    `config` snapshots the resolved layer (tile URLs included by design)
    under a `dataset` or `imagery` key — never chart data or geometry."""

    __tablename__ = "dashboard_widgets"

    # An insight appears on a dashboard at most once, enforced at the DB so
    # retries (agent after an ambiguous error, REST client after a dropped
    # response) cannot duplicate widgets. Map/text widgets are exempt.
    __table_args__ = (
        Index(
            "uq_dashboard_widgets_dashboard_insight",
            "dashboard_id",
            "insight_id",
            unique=True,
            postgresql_where=text("widget_type = 'insight'"),
        ),
    )

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    dashboard_id = Column(
        PostgresUUID, ForeignKey("dashboards.id"), nullable=False
    )
    # Order within the widget's container: its section, or the ungrouped
    # top-level list when section_id is NULL.
    position = Column(Integer, nullable=False, server_default="0")
    # The section this widget belongs to; NULL means ungrouped (top level).
    # Deleting a section leaves its widgets in place, ungrouped.
    section_id = Column(
        PostgresUUID,
        ForeignKey("dashboard_sections.id", ondelete="SET NULL"),
        nullable=True,
    )
    # "insight" | "map" — plain String like JobOrm.type; validated in Pydantic.
    widget_type = Column(String, nullable=False)
    # Deleting an insight silently drops widgets that reference it.
    insight_id = Column(
        PostgresUUID,
        ForeignKey("insights.id", ondelete="CASCADE"),
        nullable=True,
    )
    # default_view ("map"|"chart"|"table"), optional title override; for map
    # widgets a layer snapshot under exactly one of "dataset" (resolved
    # tile_url, context layers, parameters, dates) or "imagery" (Sentinel-2
    # mosaic_id + tile URLs), plus an optional viewport override.
    # A future `refresh` key (relative date window) is reserved, not implemented.
    config = Column(JSONB, nullable=False, server_default="{}")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    dashboard = relationship("DashboardOrm", back_populates="widgets")
    section = relationship("DashboardSectionOrm", back_populates="widgets")


class JobOrm(Base):
    __tablename__ = "jobs"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    thread_id = Column(String, nullable=True)
    type = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(
        DateTime, nullable=False, default=datetime.now, onupdate=datetime.now
    )

    resources = relationship(
        "JobResourceOrm",
        back_populates="job",
        order_by="JobResourceOrm.created_at",
    )


class JobResourceOrm(Base):
    __tablename__ = "job_resources"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    job_id = Column(PostgresUUID, ForeignKey("jobs.id"), nullable=False)
    resource_url = Column(String, nullable=False)
    status = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    job = relationship("JobOrm", back_populates="resources")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LangfuseTraceOrm(Base):
    """Derived analytics for one Langfuse trace (= one agent turn).

    Stores only the small derived/analytics columns — Langfuse remains the store
    of record for the full raw trace, fetched on demand for the detail view.
    Domain fields are parsed against the agent's own ``AgentState`` contract
    (src/agent/state.py); turn-level metrics are computed from the active-turn
    message window (NOT the whole accumulated history). ``session_id`` /
    ``user_id`` / ``insight_id`` are SOFT references (nullable, no FK) — many
    traces won't match (machine users, dev envs, deleted threads), so all joins
    are LEFT JOINs and resolve-rate is monitored.
    """

    __tablename__ = "langfuse_traces"

    # Langfuse trace id
    id = Column(String, primary_key=True, nullable=False)

    # Soft references (no FK by design)
    session_id = Column(String, nullable=True)  # == threads.id
    user_id = Column(String, nullable=True)  # == users.id
    environment = Column(String, nullable=True)

    # Timestamps from the trace (tz-aware UTC — deliberately not the naive
    # datetime.now convention used by older tables in this module).
    trace_timestamp = Column(DateTime(timezone=True), nullable=True)
    trace_updated_at = Column(DateTime(timezone=True), nullable=True)

    # --- Turn-level metrics ---
    # prompt/answer/turn_tool_calls are read from the active-turn window of the
    # message stream (output.messages is thread-cumulative). Tokens and cost are
    # not: see the note on the token columns below.
    prompt = Column(String, nullable=True)
    answer = Column(String, nullable=True)
    # turn_* covers EVERY LLM call in the turn, sourced from the trace's
    # generation observations (parser v3+). agent_* is the subset the agent made
    # itself; tool_* is the remainder: LLM calls made inside tools, which the
    # AIMessage stream cannot see at all, plus calls in the turn's request
    # outside the graph (thread naming, language detection; "other"). agent_tokens + tool_tokens ==
    # turn_tokens by construction. derived.tokens_by_component /
    # derived.cost_by_component break tool_* down per tool.
    turn_input_tokens = Column(Integer, nullable=True)
    turn_output_tokens = Column(Integer, nullable=True)
    turn_tokens = Column(Integer, nullable=True)
    turn_tool_calls = Column(Integer, nullable=True)
    agent_tokens = Column(Integer, nullable=True)
    tool_tokens = Column(Integer, nullable=True)
    agent_cost = Column(Float, nullable=True)
    tool_cost = Column(Float, nullable=True)
    generation_count = Column(Integer, nullable=True)
    # Passthrough from the trace top level.
    latency_seconds = Column(Float, nullable=True)
    # trace.totalCost when Langfuse populates it, else the sum over the trace's
    # priced observations (it is frequently null even when they are priced).
    total_cost = Column(Float, nullable=True)

    # Outcome primitives (durable, auditable signals). ``outcome`` is the label
    # derived FROM these — retuning the rule is a recompute, not a reparse.
    has_answer = Column(Boolean, nullable=True)
    answer_finish_reason = Column(String, nullable=True)
    answer_is_refusal = Column(Boolean, nullable=True)
    had_tool_call = Column(Boolean, nullable=True)
    tool_error_count = Column(Integer, nullable=True)
    outcome = Column(String, nullable=True)

    # --- Current-state columns (per-turn-meaningful, from output snapshot) ---
    aoi_name = Column(String, nullable=True)
    aoi_type = Column(String, nullable=True)
    primary_dataset_name = Column(String, nullable=True)
    has_insight = Column(Boolean, nullable=True)
    is_global = Column(Boolean, nullable=True)
    insight_id = Column(String, nullable=True)  # soft FK -> insights.id
    # Turn position within the session (1-based, ordered by trace_timestamp).
    # Stored (not a query-time window) so it is index-filterable; maintained by a
    # session-scoped recompute in the ingest path. Null-session traces are
    # singleton threads (turn_index 1, is_final True).
    turn_index = Column(Integer, nullable=True)
    is_final_turn_in_thread = Column(Boolean, nullable=True)

    # --- Per-turn diffs (honest "this turn" signals vs. the cumulative fields
    # above). Cross-row, so maintained by the same ingest recompute as turn_index
    # (null-session singletons are set directly in build_row).
    # insight_created_this_turn: insight_id changed to non-null on this turn.
    # datasets_analysed_this_turn: datasets new this turn (cumulative minus prior).
    insight_created_this_turn = Column(Boolean, nullable=True)
    datasets_analysed_this_turn = Column(ARRAY(String), nullable=True)

    # Long-tail + cumulative derived fields, kept out of the column set to keep
    # migrations rare. Includes turn_tools_used, turn_datasets, aoi_source,
    # aoi_count, aois, primary_dataset_id, analysis_start/end_date,
    # cache_read_tokens, language(+confidence), datasets_analysed_cumulative,
    # statistics_ids, state_snapshot, unknown_output_keys (drift detector),
    # usage_source ("observations" | "messages"), tokens_by_component,
    # cost_by_component, agent_tokens_from_messages (the independent
    # message-derived measurement of agent_tokens) and usage_split_agrees
    # (whether the two agree — False means attribution has drifted).
    derived = Column(JSONB, nullable=True)

    # Bookkeeping / drift detection
    parser_version = Column(Integer, nullable=False, default=1)
    ingested_at = Column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    parsed_at = Column(DateTime(timezone=True), nullable=True)
    parse_error = Column(String, nullable=True)
    recognized_contract = Column(Boolean, nullable=True)

    __table_args__ = (
        Index("ix_langfuse_traces_trace_timestamp", "trace_timestamp"),
        Index("ix_langfuse_traces_user_id", "user_id"),
        Index("ix_langfuse_traces_session_id", "session_id"),
        Index("ix_langfuse_traces_insight_id", "insight_id"),
        Index("ix_langfuse_traces_env_ts", "environment", "trace_timestamp"),
        Index("ix_langfuse_traces_turn_index", "turn_index"),
        # Serves "first turns, newest first" (first_turn_only) directly.
        Index(
            "ix_langfuse_traces_first_turn",
            text("trace_timestamp DESC"),
            postgresql_where=text("turn_index = 1"),
        ),
    )


class LangfuseIngestionRunOrm(Base):
    """One ingestion run (or backfill chunk): watermark bookkeeping + drift
    observability. ``fill_rates``/``fk_resolve_rates``/``unrecognized_contract_rate``
    are the primary defense against silent contract drift — alert on day-over-day
    deltas, not just on status=failed."""

    __tablename__ = "langfuse_ingestion_runs"

    id = Column(
        PostgresUUID,
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    started_at = Column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    finished_at = Column(DateTime(timezone=True), nullable=True)
    window_start = Column(DateTime(timezone=True), nullable=True)
    window_end = Column(DateTime(timezone=True), nullable=True)
    environment = Column(String, nullable=True)  # null = all environments

    traces_fetched = Column(Integer, nullable=False, default=0)
    traces_upserted = Column(Integer, nullable=False, default=0)
    chunks_total = Column(Integer, nullable=True)
    chunks_failed = Column(Integer, nullable=True)

    parser_version = Column(Integer, nullable=True)
    status = Column(String, nullable=False, default="running")
    error = Column(String, nullable=True)
    # Max trace_timestamp successfully ingested as part of a contiguous window.
    watermark = Column(DateTime(timezone=True), nullable=True)

    # Drift observability
    fill_rates = Column(JSONB, nullable=True)
    fk_resolve_rates = Column(JSONB, nullable=True)
    unrecognized_contract_rate = Column(Float, nullable=True)
