"""The VIIRS subscriptions migration upgrades and downgrades cleanly, marks
the dashboards that already have a fires widget, and lets `subscriptions` hold
a `viirs` row. Built on the throwaway database of the subscriptions
migration test."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from src.agent.datasets.handlers.analytics_handler import (
    INTEGRATED_ALERTS_ID,
    VIIRS_FIRE_ALERTS_ID,
)
from src.api.data_models import UserOrm
from tests.api.test_subscriptions_migration import (  # noqa: F401
    DB_DIR,
    _dashboard_with_widget,
    _insert,
    migration_db_url,
)

SUBSCRIPTIONS_HEAD = "b5e2a9c41d07"
BEFORE_SUBSCRIPTIONS = "f3a8c1d5b204"
PREVIOUS = "5b7e1c3a9d42"
REVISION = "c4d8e1a7b305"


def _config():
    config = Config(str(DB_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(DB_DIR / "alembic"))
    return config


def _at_previous(config):
    # The throwaway schema already holds everything between the
    # subscriptions revision and PREVIOUS, so only stamp past it.
    command.stamp(config, BEFORE_SUBSCRIPTIONS)
    command.upgrade(config, SUBSCRIPTIONS_HEAD)
    command.stamp(config, PREVIOUS)


def test_viirs_migration_up_and_down(migration_db_url):  # noqa: F811
    config = _config()
    engine = create_engine(migration_db_url)
    _at_previous(config)
    columns = lambda: {  # noqa: E731
        c["name"] for c in inspect(engine).get_columns("dashboards")
    }

    command.upgrade(config, REVISION)
    assert "eligible_for_viirs_subscription" in columns()

    command.downgrade(config, PREVIOUS)
    assert "eligible_for_viirs_subscription" not in columns()

    command.upgrade(config, REVISION)
    assert "eligible_for_viirs_subscription" in columns()
    engine.dispose()


def test_upgrade_marks_dashboards_with_a_fires_widget(
    migration_db_url,  # noqa: F811
):
    config = _config()
    engine = create_engine(migration_db_url)
    with engine.begin() as conn:
        _insert(conn, UserOrm, id="owner", name="owner", email="o@example.com")
        with_chart = _dashboard_with_widget(
            conn, chart_dataset=VIIRS_FIRE_ALERTS_ID
        )
        with_layer = _dashboard_with_widget(
            conn, layer_dataset=VIIRS_FIRE_ALERTS_ID
        )
        alerts_only = _dashboard_with_widget(
            conn, chart_dataset=INTEGRATED_ALERTS_ID
        )
    _at_previous(config)

    command.upgrade(config, REVISION)

    with engine.connect() as conn:
        eligible = dict(
            conn.execute(
                text(
                    "SELECT id, eligible_for_viirs_subscription "
                    "FROM dashboards"
                )
            ).all()
        )
    engine.dispose()
    assert eligible == {
        with_chart: True,
        with_layer: True,
        alerts_only: False,
    }


def test_subscriptions_accept_viirs_only_after_the_upgrade(
    migration_db_url,  # noqa: F811
):
    config = _config()
    engine = create_engine(migration_db_url)
    with engine.begin() as conn:
        _insert(conn, UserOrm, id="owner", name="owner", email="o@example.com")
        dashboard = _dashboard_with_widget(conn, chart_dataset=1)
        aoi = conn.execute(
            text(
                "INSERT INTO dashboard_aois "
                "(id, dashboard_id, source, src_id, subtype, name, position) "
                "VALUES (gen_random_uuid(), :d, 'gadm', 'BRA', 'country', "
                "'Brazil', 0) RETURNING id"
            ),
            {"d": dashboard},
        ).scalar_one()
    _at_previous(config)
    insert = text(
        "INSERT INTO subscriptions (dashboard_id, aoi_id, user_id, dataset, "
        "channel) VALUES (:d, :a, 'owner', 'viirs', 'email')"
    )
    values = {"d": dashboard, "a": aoi}

    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert, values)

    command.upgrade(config, REVISION)
    with engine.begin() as conn:
        conn.execute(insert, values)

    command.downgrade(config, PREVIOUS)
    with engine.connect() as conn:
        left = conn.execute(text("SELECT count(*) FROM subscriptions"))
        assert left.scalar_one() == 0
    engine.dispose()
