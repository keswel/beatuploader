"""Remember public GitHub installer counters across hosted restarts."""

import sqlalchemy as sa
from alembic import op

revision = "b81e19d2ac34"
down_revision = "e3f8a2c41b07"


def upgrade() -> None:
    op.create_table(
        "installer_counts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("counts", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("installer_counts")
