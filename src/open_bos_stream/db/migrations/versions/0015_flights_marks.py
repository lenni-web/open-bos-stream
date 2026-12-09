"""Flugbuch, Akkus, Funde und taktische Zeichen

Revision ID: 0015_flights_marks
Revises: 0014_password_links
"""

from alembic import op
import sqlalchemy as sa


revision = "0015_flights_marks"
down_revision = "0014_password_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("dji_devices") as batch:
        batch.add_column(sa.Column("operator_user_id", sa.Integer, nullable=True))
        batch.add_column(sa.Column("operator_name", sa.String(120), nullable=False, server_default=""))
        batch.add_column(sa.Column("operator_at", sa.String(32), nullable=True))
        batch.create_foreign_key(
            "fk_dji_devices_operator", "users", ["operator_user_id"], ["id"], ondelete="SET NULL")
    op.add_column("drone_records", sa.Column("gimbal_pitch", sa.Float, nullable=True))

    op.create_table(
        "flights",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("serial", sa.String(64), nullable=False),
        sa.Column("drone_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("controller_serial", sa.String(64), nullable=True),
        sa.Column("organization_id", sa.Integer,
                  sa.ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("incident_id", sa.Integer,
                  sa.ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("pilot_user_id", sa.Integer,
                  sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("pilot_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("started_at", sa.String(32), nullable=False),
        sa.Column("ended_at", sa.String(32), nullable=False),
        sa.Column("open", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("duration_s", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_height_m", sa.Float, nullable=True),
        sa.Column("max_distance_m", sa.Float, nullable=True),
        sa.Column("path_m", sa.Float, nullable=False, server_default="0"),
        sa.Column("start_latitude", sa.Float, nullable=True),
        sa.Column("start_longitude", sa.Float, nullable=True),
        sa.Column("battery_start", sa.Integer, nullable=True),
        sa.Column("battery_end", sa.Integer, nullable=True),
        sa.Column("batteries", sa.Text, nullable=False, server_default="[]"),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("updated_by", sa.String(80), nullable=False, server_default=""),
    )
    op.create_index("ix_flights_started", "flights", ["started_at"])
    op.create_index("ix_flights_serial", "flights", ["serial", "started_at"])
    op.create_index("ix_flights_pilot", "flights", ["pilot_user_id", "started_at"])

    op.create_table(
        "drone_batteries",
        sa.Column("serial", sa.String(64), primary_key=True),
        sa.Column("aircraft_serial", sa.String(64), nullable=False),
        sa.Column("cycles", sa.Integer, nullable=True),
        sa.Column("high_voltage_days", sa.Integer, nullable=True),
        sa.Column("last_percent", sa.Integer, nullable=True),
        sa.Column("last_temperature", sa.Float, nullable=True),
        sa.Column("max_temperature", sa.Float, nullable=True),
        sa.Column("min_temperature", sa.Float, nullable=True),
        sa.Column("flights", sa.Integer, nullable=False, server_default="0"),
        sa.Column("flight_seconds", sa.Integer, nullable=False, server_default="0"),
        sa.Column("warnings", sa.Text, nullable=False, server_default="[]"),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("retired", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("first_seen", sa.String(32), nullable=False),
        sa.Column("last_seen", sa.String(32), nullable=False),
    )

    op.create_table(
        "incident_marks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("incident_id", sa.Integer,
                  sa.ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("symbol", sa.String(40), nullable=False, server_default=""),
        sa.Column("label", sa.String(60), nullable=False, server_default=""),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("latitude", sa.Float, nullable=False),
        sa.Column("longitude", sa.Float, nullable=False),
        sa.Column("origin", sa.String(16), nullable=False, server_default="web"),
        sa.Column("snapshot", sa.String(200), nullable=True),
        sa.Column("created_by", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_by", sa.String(80), nullable=False, server_default=""),
        sa.Column("updated_at", sa.String(32), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("incident_marks")
    op.drop_table("drone_batteries")
    op.drop_index("ix_flights_pilot", table_name="flights")
    op.drop_index("ix_flights_serial", table_name="flights")
    op.drop_index("ix_flights_started", table_name="flights")
    op.drop_table("flights")
    with op.batch_alter_table("drone_records") as batch:
        batch.drop_column("gimbal_pitch")
    with op.batch_alter_table("dji_devices") as batch:
        batch.drop_constraint("fk_dji_devices_operator", type_="foreignkey")
        batch.drop_column("operator_at")
        batch.drop_column("operator_name")
        batch.drop_column("operator_user_id")
