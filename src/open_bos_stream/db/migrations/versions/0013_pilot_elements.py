"""In DJI Pilot 2 gezeichnete Kartenelemente

Revision ID: 0013_pilot_elements
Revises: 0012_live_quality
"""

from alembic import op
import sqlalchemy as sa


revision = "0013_pilot_elements"
down_revision = "0012_live_quality"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pilot_elements",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("serial", sa.String(64), nullable=False),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("organization_id", sa.Integer,
                  sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("user_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("name", sa.String(100), nullable=False, server_default=""),
        sa.Column("resource", sa.Text, nullable=False),
        sa.Column("created_ms", sa.Integer, nullable=False),
        sa.Column("updated_ms", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("pilot_elements")
