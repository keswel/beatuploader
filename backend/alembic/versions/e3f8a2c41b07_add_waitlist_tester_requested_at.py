"""add waitlist_signups.tester_requested_at

When an address first asked for YouTube tester access, so a tester request
from an address already on the early-release list still notifies the owner.

Revision ID: e3f8a2c41b07
Revises: d81b5e0c3a27
Create Date: 2026-12-09 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e3f8a2c41b07'
down_revision: Union[str, Sequence[str], None] = 'd81b5e0c3a27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing rows stay NULL: which of them were tester requests wasn't
    # recorded, so a later request from any of them is treated as new.
    op.add_column(
        'waitlist_signups',
        sa.Column('tester_requested_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('waitlist_signups', 'tester_requested_at')
