"""Test configuration and fixtures."""

import os
import re
import uuid
from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest
import pytest_asyncio
import structlog
from httpx import ASGITransport, AsyncClient
from sqlalchemy import NullPool, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from src.api.app import app
from src.api.auth.dependencies import fetch_user_from_rw_api
from src.api.data_models import Base, ThreadOrm, UserOrm, UserType
from src.api.routers.custom_areas import get_custom_aoi_analytics_service
from src.api.schemas import UserModel
from src.shared.aoi_search_sql import (
    SEARCH_DDL,
    TOKENS_REBUILD_SQL,
    clean_name_sql,
    name_tsv_sql,
    norm_sql,
    tsv_sql,
)
from src.shared.database import (
    close_global_pool,
    get_session_from_pool_dependency,
    initialize_global_pool,
)
from src.shared.request_context import bound_user_id

# Test database settings
if os.getenv("TEST_DATABASE_URL"):
    TEST_DB_URL = os.getenv("TEST_DATABASE_URL")
else:
    TEST_DB_URL = f"{os.getenv('DATABASE_URL')}_test"
engine_test = create_async_engine(TEST_DB_URL, poolclass=NullPool)
Session = sessionmaker(bind=engine_test, expire_on_commit=False)
async_session_maker = sessionmaker(
    engine_test,
    class_=AsyncSession,
    expire_on_commit=False,
)

Base.metadata.bind = engine_test


# One valid square, for any test that needs a geometry but asserts nothing
# about it (the transform still derives bbox and area from it).
UNIT_SQUARE_WKT = "POLYGON((0 0, 0 1, 1 1, 1 0, 0 0))"


async def seed_reference_aoi(
    source,
    source_id,
    name,
    subtype,
    *,
    geometry_wkt=UNIT_SQUARE_WKT,
    bbox=(0, 0, 1, 1),
    is_disputed=False,
    variants=(),
    designation=None,
):
    """Insert a reference AOI as build-aois does, with raw SQL and real geometry.

    A reference source never reaches ``aois`` through the ORM. Only the
    custom-area mirror does. This helper therefore uses the same write path as
    the real code. The caller passes ``bbox`` instead of deriving it, so a test
    can seed a bbox that disagrees with the geometry and show which one a read
    path uses. ``None`` leaves the bbox null.
    """
    # The search columns follow the corpus convention: the leaf is the first
    # comma segment of the name, the context the rest. *variants* seed extra
    # ``aoi_names`` rows, as GADM's VARNAME or WDPA's orig_name would;
    # *designation* is what WDPA's desig_eng or LandMark's category would be.
    leaf = clean_name_sql("split_part(:name, ',', 1)")
    context = "NULLIF(btrim(substr(:name, length(split_part(:name, ',', 1)) + 2)), '')"
    async with async_session_maker() as session:
        aoi_id = await session.scalar(
            text(
                "INSERT INTO aois "
                "(source, source_id, name, subtype, geometry, bbox, "
                " is_disputed, leaf, leaf_norm, designation, search_tsv, "
                " name_tsv) "
                "SELECT :source, :source_id, :name, :subtype, "
                " ST_Multi(ST_GeomFromText(:geometry_wkt, 4326)), "
                " :bbox, :is_disputed, s.leaf, "
                f" {norm_sql('s.leaf')}, s.designation, "
                f" {tsv_sql('s.leaf', ':variants', 's.context', ':name')}, "
                f" {name_tsv_sql('s.leaf', ':variants', 's.designation')} "
                f"FROM (SELECT {leaf} AS leaf, {context} AS context, "
                " CAST(:designation AS text) AS designation) s "
                "RETURNING id"
            ),
            {
                "source": source,
                "source_id": source_id,
                "name": name,
                "subtype": subtype,
                "geometry_wkt": geometry_wkt,
                "bbox": list(bbox) if bbox is not None else None,
                "is_disputed": is_disputed,
                "variants": " ".join(variants) or None,
                "designation": designation,
            },
        )
        if variants:
            await session.execute(
                text(
                    "INSERT INTO aoi_names (aoi_id, name, name_norm, kind) "
                    "SELECT :aoi_id, v.name, "
                    f"{norm_sql('v.name')}, 'variant' "
                    "FROM unnest(CAST(:variants AS text[])) AS v(name) "
                    "WHERE btrim(v.name) <> '' "
                    "ON CONFLICT DO NOTHING"
                ),
                {"aoi_id": aoi_id, "variants": list(variants)},
            )
        await session.commit()


def tsvector_lexemes(tsv_text: str) -> dict[str, set[str]]:
    """Parse a tsvector's text form into ``{lexeme: weights}``.

    ``'reserve':3A,7B 'nature':6B`` gives ``{"reserve": {"A", "B"},
    "nature": {"B"}}``. Positions are dropped: a test that pins them breaks
    on any reordering of the vector's inputs, which is never the point.
    """
    lexemes: dict[str, set[str]] = {}
    for match in re.finditer(r"'((?:[^']|'')*)':([\d,ABCD]+)", tsv_text or ""):
        weights = {w for w in match.group(2) if w in "ABCD"} or {"D"}
        lexemes.setdefault(match.group(1).replace("''", "'"), set()).update(
            weights
        )
    return lexemes


def has_lexeme(tsv_text: str, lexeme: str, weight: str) -> bool:
    """Whether *tsv_text* carries *lexeme* at *weight*."""
    return weight in tsvector_lexemes(tsv_text).get(lexeme, set())


async def rebuild_search_tokens() -> None:
    """Rebuild ``aoi_search_tokens`` from the seeded rows, as build-aois does."""
    async with async_session_maker() as session:
        for statement in TOKENS_REBUILD_SQL:
            await session.execute(text(statement))
        await session.commit()


async def override_get_session_from_pool_dependency() -> (
    AsyncGenerator[AsyncSession, None]
):
    async with async_session_maker() as session:
        yield session


app.dependency_overrides[get_session_from_pool_dependency] = (
    override_get_session_from_pool_dependency
)


# Mock replay_chat function for tests to avoid checkpointer table dependencies
async def mock_replay_chat(thread_id):
    """Mock replay_chat that returns empty conversation history for tests."""

    def pack(data):
        import json

        return json.dumps(data) + "\n"

    # Return minimal conversation history for tests
    yield pack(
        {
            "node": "agent",
            "timestamp": "2025-01-01T00:00:00Z",
            "update": '{"messages": [{"type": "human", "content": "Test message"}]}',
        }
    )


# Apply the mock globally for all tests
patcher = patch("src.api.routers.threads.replay_chat", mock_replay_chat)
patcher.start()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def test_db():
    """Create test database and clear it after each test."""
    # Set up test database
    async with engine_test.begin() as conn:
        # The migrations create these extensions, but the test schema comes from
        # create_all, which never runs a migration. postgis must exist before
        # create_all, because create_all emits aois.geometry as a geometry
        # column.
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        # The search migration runs the same statements: unaccent and the
        # aoi_search text search configuration that every tsvector uses.
        for statement in SEARCH_DDL:
            await conn.execute(text(statement))
        await conn.run_sync(Base.metadata.create_all)
    yield
    # Clean up
    patcher.stop()  # Stop the replay_chat mock
    # Clean databases
    async with engine_test.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture(scope="session")
async def client() -> AsyncClient:
    t = ASGITransport(app=app)
    async with AsyncClient(transport=t, base_url="http://test") as client:
        yield client


async def clear_tables():
    """Truncate all tables after running each test."""
    async with async_session_maker() as session:
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(
                text(f"TRUNCATE {table.name} RESTART IDENTITY CASCADE;"),
            )
        await session.commit()


@pytest_asyncio.fixture(autouse=True, scope="function")
async def test_db_session():
    yield engine_test
    await clear_tables()
    await engine_test.dispose()


class FakeCustomAoiAnalyticsService:
    def __init__(self):
        self.saved = []
        self.deleted = []
        self.on_call = lambda: None

    async def save(self, aois):
        self.on_call()
        self.saved.append(aois)

    async def delete(self, area_id):
        self.on_call()
        self.deleted.append(str(area_id))


@pytest.fixture(autouse=True, scope="function")
def custom_aoi_analytics():
    """Keep custom area writes from reaching the analytics API."""
    service = FakeCustomAoiAnalyticsService()
    app.dependency_overrides[get_custom_aoi_analytics_service] = (
        lambda: service
    )
    yield service
    app.dependency_overrides.pop(get_custom_aoi_analytics_service, None)


@pytest.fixture
def captured_logs():
    """The structlog records the test emits, as dicts with ``event``,
    ``log_level`` and the logged fields. Bound contextvars are not merged in:
    call ``structlog.contextvars.get_contextvars()`` for those.

    ``capture_logs`` sees module loggers even after they were cached; see
    tests/unit/shared/test_log_capture.py.
    """
    with structlog.testing.capture_logs() as records:
        yield records


def logged(records, level, event=None):
    """The ``captured_logs`` records of ``level``, and of ``event`` when
    given, in the order they were logged."""
    return [
        r
        for r in records
        if r["log_level"] == level and event in (None, r["event"])
    ]


@pytest.fixture(autouse=True, scope="function")
def clear_auth_state():
    """Ensure auth state is cleared between tests."""
    yield
    # Clean up any auth overrides after each test
    app.dependency_overrides.pop(fetch_user_from_rw_api, None)


@pytest_asyncio.fixture(scope="function")
async def user() -> UserOrm:
    async with async_session_maker() as session:
        u = UserOrm(
            name="test-user-wri",
            id="test-user-wri",
            email="admin@wri.org",
        )
        session.add(u)
        await session.commit()
        return u


@pytest_asyncio.fixture(scope="function")
async def user_ds() -> UserOrm:
    async with async_session_maker() as session:
        u = UserOrm(
            name="test-user-ds",
            id="test-user-ds",
            email="admin@developmentseed.org",
        )
        session.add(u)
        await session.commit()
        return u


@pytest.fixture(scope="function")
def auth_override():
    # Store the original dependency before any changes
    original_dependency = app.dependency_overrides.get(fetch_user_from_rw_api)

    def _auth_override(user_id: str):
        nonlocal original_dependency
        # Store the original dependency if we haven't already
        if original_dependency is None:
            original_dependency = app.dependency_overrides.get(
                fetch_user_from_rw_api
            )
        app.dependency_overrides[fetch_user_from_rw_api] = (
            lambda: UserModel.model_validate(
                {
                    "id": user_id,
                    "name": user_id,
                    "email": "admin@wri.org",
                    "createdAt": "2024-01-01T00:00:00Z",
                    "updatedAt": "2024-01-01T00:00:00Z",
                }
            )
        )

    yield _auth_override

    # Always restore to the original state
    if original_dependency is not None:
        app.dependency_overrides[fetch_user_from_rw_api] = original_dependency
    else:
        app.dependency_overrides.pop(fetch_user_from_rw_api, None)


@pytest_asyncio.fixture(scope="session")
async def thread_factory():
    """Create a thread fixture."""

    async def _thread(user_id: str):
        unique_id = str(uuid.uuid4())[:8]

        async with async_session_maker() as session:
            # First, ensure the user exists (create if not exists)
            stmt = select(UserOrm).filter_by(id=user_id)
            result = await session.execute(stmt)
            user = result.scalars().first()

            if not user:
                # Create the user if it doesn't exist
                user = UserOrm(
                    id=user_id, name=user_id, email=f"{user_id}@example.com"
                )
                session.add(user)
                await session.commit()

            # Create test thread that belongs to the user
            thread = ThreadOrm(
                id=f"test-thread-{unique_id}",
                user_id=user_id,  # Must match mocked user ID
                agent_id="test-agent",
                name="Test Thread",
                is_public=False,  # Default to private
            )
            session.add(thread)
            await session.commit()
            await session.refresh(thread)

            return thread

    return _thread


@pytest.fixture(scope="function")
def structlog_context():
    """Bind the request-context test user ID for all tests."""
    with bound_user_id("test-user-123"):
        yield


@pytest_asyncio.fixture(scope="function", autouse=True)
async def test_db_pool():
    """Initialize global database pool for pick_aoi tests."""
    await initialize_global_pool(TEST_DB_URL)
    yield
    await close_global_pool()


@pytest_asyncio.fixture(scope="function")
async def admin_user_factory():
    """Create admin user fixture."""

    async def _admin_user(email: str):
        async with async_session_maker() as session:
            # Create admin user
            admin_user = UserOrm(
                id=f"admin-{email.split('@')[0]}",
                name=f"Admin {email.split('@')[0]}",
                email=email,
                user_type=UserType.ADMIN.value,
            )
            session.add(admin_user)
            await session.commit()
            await session.refresh(admin_user)
            return admin_user

    return _admin_user


@pytest_asyncio.fixture(scope="function")
async def superuser_factory():
    """Create superuser fixture."""

    async def _superuser(email: str):
        async with async_session_maker() as session:
            superuser = UserOrm(
                id=f"superuser-{email.split('@')[0]}",
                name=f"Superuser {email.split('@')[0]}",
                email=email,
                user_type=UserType.SUPERUSER.value,
            )
            session.add(superuser)
            await session.commit()
            await session.refresh(superuser)
            return superuser

    return _superuser
