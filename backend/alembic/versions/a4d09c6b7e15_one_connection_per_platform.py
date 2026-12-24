"""one platform connection per user and platform

Two sign-ins finishing together could each insert a row, and readers then
picked either. Keep the newest working one of each and make the pair unique.

Revision ID: a4d09c6b7e15
Revises: b81e19d2ac34
Create Date: 2026-12-24 12:00:00.000000

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a4d09c6b7e15'
down_revision: str | Sequence[str] | None = 'b81e19d2ac34'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A connected row beats a flagged one; then the latest sign-in, whose
    # tokens are the ones still valid.
    op.execute(
        """
        DELETE FROM platform_connections WHERE id IN (
            SELECT id FROM (
                SELECT id, ROW_NUMBER() OVER (
                    PARTITION BY user_id, provider
                    ORDER BY
                        CASE WHEN status = 'connected' THEN 0 ELSE 1 END,
                        CASE WHEN connected_at IS NULL THEN 1 ELSE 0 END,
                        connected_at DESC,
                        id DESC
                ) AS place
                FROM platform_connections
            ) AS ranked
            WHERE place > 1
        )
        """
    )
    op.create_index(
        'uq_platform_connections_user_provider',
        'platform_connections',
        ['user_id', 'provider'],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index('uq_platform_connections_user_provider', table_name='platform_connections')
