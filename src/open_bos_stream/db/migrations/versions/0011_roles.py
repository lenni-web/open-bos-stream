"""Rollen und ihre Rechte in der Datenbank

Revision ID: 0011_roles
Revises: 0010_dji_live
"""

from alembic import op
import sqlalchemy as sa


revision = "0011_roles"
down_revision = "0010_dji_live"
branch_labels = None
depends_on = None


# Bewusst ausgeschrieben statt aus dem Code gelesen: Der Anfangsstand dieser
# Migration bleibt gleich, auch wenn sich Module später ändern.
ADMIN = {
    "incidents": 3, "checklists": 3, "library": 2, "live": 1, "media": 3,
    "guestlinks": 2, "drones": 3, "organization": 3, "users": 3,
}
ROLES = (
    ("viewer", "Zuschauer", None, 1, {
        "incidents": 1, "checklists": 1, "library": 1, "live": 1, "drones": 1,
        "organization": 1,
    }),
    ("operator", "Drohnenteam", None, 2, {
        "incidents": 2, "checklists": 2, "library": 2, "live": 1, "media": 2,
        "guestlinks": 2, "drones": 2, "organization": 1, "capture": 1,
    }),
    ("admin", "Wehr-Admin", None, 3, {**ADMIN, "capture": 1, "server": 1}),
    ("ortsbrandmeister", "Ortsbrandmeister", "ortsfeuerwehr", 4, {**ADMIN, "capture": 1}),
)


def upgrade() -> None:
    roles = op.create_table(
        "roles",
        sa.Column("key", sa.String(16), primary_key=True),
        sa.Column("name", sa.String(60), nullable=False, unique=True),
        sa.Column("organization_kind", sa.String(40), nullable=True),
        sa.Column("builtin", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("position", sa.Integer, nullable=False),
    )
    permissions = op.create_table(
        "role_permissions",
        sa.Column(
            "role_key", sa.String(16),
            sa.ForeignKey("roles.key", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("permission", sa.String(32), primary_key=True),
        sa.Column("level", sa.Integer, nullable=False),
    )
    op.bulk_insert(roles, [
        {"key": key, "name": name, "organization_kind": kind, "builtin": True, "position": position}
        for key, name, kind, position, _ in ROLES
    ])
    op.bulk_insert(permissions, [
        {"role_key": key, "permission": permission, "level": level}
        for key, _name, _kind, _position, granted in ROLES
        for permission, level in granted.items()
    ])


def downgrade() -> None:
    # Eigene Rollen kennt die alte Version nicht: Sie werden zu „Zuschauer“.
    custom = "role NOT IN ('viewer', 'operator', 'admin', 'ortsbrandmeister')"
    op.execute(
        f"DELETE FROM memberships WHERE {custom} AND EXISTS ("
        "SELECT 1 FROM memberships AS other WHERE other.user_id = memberships.user_id "
        "AND other.organization_id = memberships.organization_id "
        "AND (other.role IN ('viewer', 'operator', 'admin', 'ortsbrandmeister') "
        "OR other.id < memberships.id))"
    )
    op.execute(f"UPDATE memberships SET role = 'viewer' WHERE {custom}")
    op.drop_table("role_permissions")
    op.drop_table("roles")
