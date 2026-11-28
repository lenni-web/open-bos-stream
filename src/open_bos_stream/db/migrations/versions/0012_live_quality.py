"""Livebild-Qualität je DJI-Drohne

Revision ID: 0012_live_quality
Revises: 0011_roles
"""

from alembic import op
import sqlalchemy as sa


revision = "0012_live_quality"
down_revision = "0011_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dji_devices", sa.Column("live_quality", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("dji_devices") as batch:
        batch.drop_column("live_quality")
