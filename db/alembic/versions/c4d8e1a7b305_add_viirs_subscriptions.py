"""add viirs subscriptions

Revision ID: c4d8e1a7b305
Revises: 5b7e1c3a9d42
Create Date: 2026-12-15 10:00:00.000000

Lets a dashboard subscribe to fires (VIIRS) alert emails, apart from its
integrated alerts email: a new `viirs` dataset on `subscriptions`, and
`dashboards.eligible_for_viirs_subscription`, true while the dashboard has a
VIIRS fire alerts chart, map or alerts widget (backfilled like
`eligible_for_subscription`). Nobody starts subscribed.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4d8e1a7b305"
down_revision: Union[str, None] = "5b7e1c3a9d42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The VIIRS fire alerts dataset id in the dataset catalog.
VIIRS_FIRE_ALERTS_DATASET_ID = 13

DATASET_CHECK = "subscription_dataset"


def _dataset_column(*values: str) -> sa.Enum:
    return sa.Enum(
        *values,
        name=DATASET_CHECK,
        native_enum=False,
        create_constraint=True,
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "dashboards",
        sa.Column(
            "eligible_for_viirs_subscription",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )
    op.execute(
        sa.text(
            """
            UPDATE dashboards SET eligible_for_viirs_subscription = true
            WHERE EXISTS (
                SELECT 1
                FROM dashboard_widgets AS widget
                LEFT JOIN insight_charts AS chart
                    ON chart.insight_id = widget.insight_id
                WHERE widget.dashboard_id = dashboards.id
                AND (
                    chart.dataset_id = :dataset_id
                    OR widget.config -> 'dataset' ->> 'dataset_id'
                        = CAST(:dataset_id AS text)
                )
            )
            """
        ).bindparams(dataset_id=VIIRS_FIRE_ALERTS_DATASET_ID)
    )
    with op.batch_alter_table("subscriptions") as batch:
        batch.alter_column(
            "dataset",
            existing_type=_dataset_column("integrated_alerts"),
            type_=_dataset_column("integrated_alerts", "viirs"),
            existing_nullable=False,
        )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(sa.text("DELETE FROM subscriptions WHERE dataset = 'viirs'"))
    with op.batch_alter_table("subscriptions") as batch:
        batch.alter_column(
            "dataset",
            existing_type=_dataset_column("integrated_alerts", "viirs"),
            type_=_dataset_column("integrated_alerts"),
            existing_nullable=False,
        )
    op.drop_column("dashboards", "eligible_for_viirs_subscription")
