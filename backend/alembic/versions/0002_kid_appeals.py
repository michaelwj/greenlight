"""Kid appeals: a denied request can be sent back for one more look.

Revision ID: 0002_kid_appeals
Revises: 0001_greenlight_initial
Create Date: 2026-10-21
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_kid_appeals"
down_revision = "0001_greenlight_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("youtube_requests", sa.Column("kid_note", sa.Text(), nullable=True))
    op.add_column(
        "youtube_requests",
        sa.Column("appeal_count", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("youtube_requests", "appeal_count")
    op.drop_column("youtube_requests", "kid_note")
