"""add statistics.aoi_id_to_name

Revision ID: c4e7a2d91b30
Revises: 5b7e1c3a9d42
Create Date: 2026-12-10 12:00:00.000000

``statistics.aoi_id_to_name`` maps each ``aoi_id`` value of the analytics
result to the area name. ``generate_insights`` loads a pull by its id and
re-applies the map after it fetches the rows, so chart labels show names and
not GADM ids. Nullable with no backfill: a pull stored before this revision
falls back to its ``aoi_names``.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4e7a2d91b30"
down_revision: Union[str, None] = "5b7e1c3a9d42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "statistics",
        sa.Column(
            "aoi_id_to_name",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("statistics", "aoi_id_to_name")
