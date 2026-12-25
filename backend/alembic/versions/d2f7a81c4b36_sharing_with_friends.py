"""sharing with friends

Revision ID: d2f7a81c4b36
Revises: a4d09c6b7e15
Create Date: 2026-12-24 16:07:09.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'd2f7a81c4b36'
down_revision: str | Sequence[str] | None = 'a4d09c6b7e15'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('collab_peers',
    sa.Column('id', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('collab_profile',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('secret_key_encrypted', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('collab_tracks',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('record', sa.JSON(), nullable=False),
    sa.Column('left', sa.Boolean(), nullable=False),
    sa.Column('project', sa.String(length=255), nullable=True),
    sa.Column('folder', sa.String(length=1024), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('collab_marks',
    sa.Column('track_id', sa.String(length=32), nullable=False),
    sa.Column('member', sa.String(length=64), nullable=False),
    sa.Column('record', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['track_id'], ['collab_tracks.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('track_id', 'member')
    )
    op.create_table('collab_versions',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('track_id', sa.String(length=32), nullable=False),
    sa.Column('record', sa.JSON(), nullable=False),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('folder', sa.String(length=1024), nullable=True),
    sa.Column('seen', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['track_id'], ['collab_tracks.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_collab_versions_track_id'), 'collab_versions', ['track_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_collab_versions_track_id'), table_name='collab_versions')
    op.drop_table('collab_versions')
    op.drop_table('collab_marks')
    op.drop_table('collab_tracks')
    op.drop_table('collab_profile')
    op.drop_table('collab_peers')
