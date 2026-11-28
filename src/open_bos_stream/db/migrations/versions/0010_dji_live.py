"""Livebild und Autostart je DJI-Drohne

Revision ID: 0010_dji_live
Revises: 0009_incident_org_periods
"""

from alembic import op
import sqlalchemy as sa


revision = "0010_dji_live"
down_revision = "0009_incident_org_periods"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dji_devices", sa.Column("source_id", sa.String(64), nullable=True))
    op.add_column("dji_devices", sa.Column("autostart", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("dji_devices") as batch:
        batch.drop_column("autostart")
        batch.drop_column("source_id")
