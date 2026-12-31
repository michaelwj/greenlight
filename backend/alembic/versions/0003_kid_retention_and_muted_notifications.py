"""Per-kid video retention, and notification types a parent switched off.

Revision ID: 0003_kid_retention_and_mutes
Revises: 0002_kid_appeals
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_kid_retention_and_mutes"
down_revision = "0002_kid_appeals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("children", sa.Column("video_retention_days", sa.Integer(), nullable=True))
    op.add_column("parent_users", sa.Column("muted_notifications", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("parent_users", "muted_notifications")
    op.drop_column("children", "video_retention_days")
