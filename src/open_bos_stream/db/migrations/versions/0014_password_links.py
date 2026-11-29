"""Einmal-Links zum Setzen des Passworts

Revision ID: 0014_password_links
Revises: 0013_pilot_elements
"""

from alembic import op
import sqlalchemy as sa


revision = "0014_password_links"
down_revision = "0013_pilot_elements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "password_links",
        sa.Column("user_id", sa.Integer,
                  sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("purpose", sa.String(8), nullable=False),
        sa.Column("stamp", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("password_links")
