"""Organisationsbaum, Konten, Mitgliedschaften und Fernpilotennachweise.

Rechte vererben sich im Baum nach unten: Eine Rolle in einer
Organisation gilt auch für alle Organisationen darunter. Eine Rolle in
der obersten Organisation (Landkreis) gilt damit im ganzen Landkreis.
"""

from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from open_bos_stream.auth.permissions import (
    FLAGS,
    MANAGE,
    MODULES,
    OPERATE,
    clean_permissions,
)
from open_bos_stream.db.database import Database
from open_bos_stream.db.schema import (
    ORGANIZATION_KINDS,
    ORGANIZATION_PARENT_KINDS,
    QUALIFICATION_KINDS,
    audit_log,
    memberships,
    organizations,
    qualifications,
    role_permissions,
    roles,
    users,
)


DEFAULT_ROOT_NAME = "Landkreis"
DEFAULT_START_NAME = "Meine Feuerwehr"


class OrgError(ValueError):
    """Ungültige Änderung an Organisationen oder Konten."""


NAME_LIMITS = {"first_name": 60, "last_name": 60, "nickname": 40}


def clean_name(value, limit: int) -> str:
    """Name ohne Steuerzeichen und überzählige Leerzeichen."""

    text = " ".join("".join(ch for ch in str(value or "") if ch.isprintable()).split())
    return text[:limit]


def compose_display_name(first_name: str, last_name: str, fallback: str = "") -> str:
    full = f"{first_name} {last_name}".strip()
    return (full or fallback.strip())[:80]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def check_role(role: dict, organization: dict) -> None:
    """Passt die Rolle zur Art der Organisation?"""

    kind = role.get("organization_kind")
    if kind and organization["kind"] != kind:
        raise OrgError(
            f"Die Rolle {role['name']} gibt es nur in einer "
            f"{ORGANIZATION_KINDS[kind]}."
        )


def role_grants(role: dict, *, at_root: bool) -> dict[str, int]:
    """Rechte, die eine Rolle an einer Stelle tatsächlich verleiht.

    „Server-Einstellungen“ wirkt nur in der obersten Organisation.
    """

    grants = dict(role["permissions"])
    if not at_root:
        grants.pop("server", None)
    return grants


def fits_under(kind: str, parent_kind: str) -> bool:
    return parent_kind in ORGANIZATION_PARENT_KINDS.get(kind, ())


def check_parent(kind: str, parent: dict) -> None:
    """Passt die Art unter die übergeordnete Organisation?"""

    if parent["archived"]:
        raise OrgError("Die übergeordnete Organisation ist archiviert.")
    if not fits_under(kind, parent["kind"]):
        raise OrgError(
            f"Eine Organisation der Art {ORGANIZATION_KINDS[kind]} kann nicht "
            f"unter einer {ORGANIZATION_KINDS.get(parent['kind'], parent['kind'])} liegen."
            if parent["kind"] != "landkreis" else
            f"Eine Organisation der Art {ORGANIZATION_KINDS[kind]} kann nicht "
            "unter einem Landkreis liegen."
        )


@dataclass
class Scope:
    """Welche Rechte ein Konto wo hat (Organisationen inklusive Unterbaum)."""

    # Je Modul die Organisationen für Ansehen, Bedienen, Verwalten.
    rights: dict[str, tuple[set[int], set[int], set[int]]] = field(
        default_factory=lambda: {module: (set(), set(), set()) for module in MODULES}
    )
    capture: set[int] = field(default_factory=set)
    # Kreis-Admin oder Superadmin: serverweite Einstellungen.
    server_admin: bool = False
    platform_admin: bool = False

    def orgs(self, module: str, level: int) -> set[int]:
        return self.rights[module][level - 1]

    def as_dict(self) -> dict:
        return {
            "rights": {
                module: tuple(frozenset(item) for item in levels)
                for module, levels in self.rights.items()
            },
            "capture_orgs": frozenset(self.capture),
            "server_admin": self.server_admin,
            "platform_admin": self.platform_admin,
        }


class OrgService:
    def __init__(self, database: Database) -> None:
        self.db = database
        self._lock = threading.RLock()
        # Änderungszähler für zwischengespeicherte Rechte (auth/service.py):
        # steigt bei jeder Änderung an Organisationen, Konten, Mitgliedschaften
        # und Einsätzen.
        self.revision = 0
        self._roles_cache: tuple[int, list[dict]] | None = None

    def bump(self) -> None:
        with self._lock:
            self.revision += 1

    # -----------------------------------------------------
    # Organisationen
    # -----------------------------------------------------

    def organizations(self, *, include_archived: bool = True) -> list[dict]:
        query = select(organizations).order_by(organizations.c.name)
        if not include_archived:
            query = query.where(organizations.c.archived.is_(False))
        with self.db.engine.connect() as connection:
            return [dict(row._mapping) for row in connection.execute(query)]

    def organization(self, organization_id: int) -> dict | None:
        with self.db.engine.connect() as connection:
            row = connection.execute(
                select(organizations).where(organizations.c.id == organization_id)
            ).first()
        return dict(row._mapping) if row else None

    def _children_map(self) -> dict[int | None, list[int]]:
        children: dict[int | None, list[int]] = {}
        for org in self.organizations():
            children.setdefault(org["parent_id"], []).append(org["id"])
        return children

    def descendants(self, organization_ids) -> set[int]:
        """Organisationen samt allen darunter liegenden."""

        children = self._children_map()
        result: set[int] = set()
        stack = list(organization_ids)
        while stack:
            current = stack.pop()
            if current in result:
                continue
            result.add(current)
            stack.extend(children.get(current, []))
        return result

    def ancestors(self, organization_id: int) -> list[int]:
        parents = {org["id"]: org["parent_id"] for org in self.organizations()}
        chain = []
        current = parents.get(organization_id)
        while current is not None and current not in chain:
            chain.append(current)
            current = parents.get(current)
        return chain

    def root_ids(self) -> set[int]:
        return {org["id"] for org in self.organizations() if org["parent_id"] is None}

    def ensure_base(self) -> tuple[int, int]:
        """Landkreis und Start-Organisation anlegen, falls noch keine da sind."""

        with self._lock:
            existing = self.organizations()
            if not existing:
                root = self.create_organization(
                    name=DEFAULT_ROOT_NAME,
                    kind="landkreis",
                    parent_id=None,
                    actor="System",
                    allow_root=True,
                )
                start = self.create_organization(
                    name=DEFAULT_START_NAME,
                    kind="ortsfeuerwehr",
                    parent_id=root["id"],
                    actor="System",
                )
                return root["id"], start["id"]
            return min(self.root_ids()), self.default_organization_id()

    def default_organization_id(self) -> int:
        """Erste Wehr unterhalb der Wurzel (Start-Organisation)."""

        candidates = [
            org["id"]
            for org in self.organizations()
            if org["parent_id"] is not None and not org["archived"]
        ]
        if candidates:
            return min(candidates)
        roots = self.root_ids()
        if not roots:
            raise OrgError("Es ist noch keine Organisation angelegt.")
        return min(roots)

    def create_organization(
        self,
        *,
        name: str,
        kind: str,
        parent_id: int | None,
        short_name: str = "",
        latitude: float | None = None,
        longitude: float | None = None,
        actor: str = "",
        allow_root: bool = False,
    ) -> dict:
        name = name.strip()
        if not 2 <= len(name) <= 120:
            raise OrgError("Der Name muss 2 bis 120 Zeichen lang sein.")
        if kind not in ORGANIZATION_KINDS:
            raise OrgError("Unbekannte Art der Organisation.")
        if parent_id is None and not allow_root:
            raise OrgError("Bitte eine übergeordnete Organisation wählen.")
        if parent_id is not None:
            parent = self.organization(parent_id)
            if parent is None:
                raise OrgError("Die übergeordnete Organisation gibt es nicht.")
            check_parent(kind, parent)
        values = {
            "name": name,
            "short_name": short_name.strip()[:40],
            "kind": kind,
            "parent_id": parent_id,
            "latitude": latitude,
            "longitude": longitude,
            "archived": False,
            "created_at": now_iso(),
        }
        with self.db.engine.begin() as connection:
            new_id = connection.execute(insert(organizations).values(**values)).inserted_primary_key[0]
        self.audit(actor, "Organisation angelegt", name, new_id)
        return {"id": new_id, **values}

    def update_organization(self, organization_id: int, *, actor: str = "", **changes) -> dict:
        current = self.organization(organization_id)
        if current is None:
            raise OrgError("Organisation nicht gefunden.")
        allowed = {"name", "short_name", "kind", "parent_id", "latitude", "longitude", "archived"}
        values = {key: value for key, value in changes.items() if key in allowed}
        if "name" in values:
            values["name"] = str(values["name"]).strip()
            if not 2 <= len(values["name"]) <= 120:
                raise OrgError("Der Name muss 2 bis 120 Zeichen lang sein.")
        if "kind" in values and values["kind"] not in ORGANIZATION_KINDS:
            raise OrgError("Unbekannte Art der Organisation.")
        if "parent_id" in values and values["parent_id"] != current["parent_id"]:
            parent = values["parent_id"]
            if current["parent_id"] is None:
                raise OrgError("Die oberste Organisation lässt sich nicht verschieben.")
            if parent is None or self.organization(parent) is None:
                raise OrgError("Die übergeordnete Organisation gibt es nicht.")
            if parent in self.descendants([organization_id]):
                raise OrgError("Eine Organisation kann nicht unter sich selbst liegen.")
        if "kind" in values and values["kind"] != current["kind"]:
            known = {role["key"]: role for role in self.roles()}
            for item in self.memberships():
                if item["organization_id"] == organization_id and item["role"] in known:
                    check_role(known[item["role"]], {**current, "kind": values["kind"]})
        kind = values.get("kind", current["kind"])
        parent_id = values.get("parent_id", current["parent_id"])
        moved = parent_id != current["parent_id"]
        if parent_id is not None and (moved or kind != current["kind"]):
            check_parent(kind, self.organization(parent_id))
        if kind != current["kind"]:
            # Untereinheiten, die bisher passten, müssen auch weiter passen.
            for child in self.organizations():
                if (
                    child["parent_id"] == organization_id
                    and fits_under(child["kind"], current["kind"])
                    and not fits_under(child["kind"], kind)
                ):
                    raise OrgError(
                        f"„{child['name']}“ kann nicht unter der neuen Art liegen. "
                        "Bitte zuerst die Untereinheiten verschieben."
                    )
        if not values:
            return current
        with self.db.engine.begin() as connection:
            connection.execute(
                update(organizations)
                .where(organizations.c.id == organization_id)
                .values(**values)
            )
        if moved:
            self.audit(
                actor,
                "Organisation verschoben",
                f"{current['name']} → {self.organization(parent_id)['name']}",
                organization_id,
            )
        else:
            self.audit(actor, "Organisation geändert", current["name"], organization_id)
        return self.organization(organization_id)

    def delete_organization(self, organization_id: int, *, actor: str = "") -> None:
        current = self.organization(organization_id)
        if current is None:
            raise OrgError("Organisation nicht gefunden.")
        if current["parent_id"] is None:
            raise OrgError("Die oberste Organisation lässt sich nicht löschen.")
        with self.db.engine.connect() as connection:
            has_children = connection.execute(
                select(func.count()).select_from(organizations).where(
                    organizations.c.parent_id == organization_id
                )
            ).scalar_one()
            has_members = connection.execute(
                select(func.count()).select_from(memberships).where(
                    memberships.c.organization_id == organization_id
                )
            ).scalar_one()
        if has_children or has_members:
            raise OrgError(
                "Nur leere Organisationen ohne Untereinheiten und Mitglieder "
                "lassen sich löschen. Sonst bitte archivieren."
            )
        try:
            with self.db.engine.begin() as connection:
                connection.execute(
                    delete(organizations).where(organizations.c.id == organization_id)
                )
        except IntegrityError as exc:
            # z. B. Einsätze, die diese Wehr geführt hat oder an denen sie beteiligt war.
            raise OrgError(
                "Diese Organisation kommt in Einsätzen, Checklisten oder Dokumenten vor "
                "und bleibt für die Dokumentation erhalten. Bitte archivieren."
            ) from exc
        self.audit(actor, "Organisation gelöscht", current["name"], current["parent_id"])

    # -----------------------------------------------------
    # Konten
    # -----------------------------------------------------

    def user_count(self) -> int:
        with self.db.engine.connect() as connection:
            return connection.execute(select(func.count()).select_from(users)).scalar_one()

    def users(self) -> list[dict]:
        with self.db.engine.connect() as connection:
            rows = connection.execute(select(users).order_by(users.c.username)).all()
        return [dict(row._mapping) for row in rows]

    def user_by_username(self, username: str) -> dict | None:
        with self.db.engine.connect() as connection:
            row = connection.execute(
                select(users).where(users.c.username == username)
            ).first()
        return dict(row._mapping) if row else None

    def user_by_id(self, user_id: int) -> dict | None:
        with self.db.engine.connect() as connection:
            row = connection.execute(select(users).where(users.c.id == user_id)).first()
        return dict(row._mapping) if row else None

    def users_by_email(self, email: str) -> list[dict]:
        wanted = email.strip().casefold()
        if not wanted:
            return []
        return [user for user in self.users() if user["email"].strip().casefold() == wanted]

    def ensure_email_free(self, email: str, user_id: int | None = None) -> None:
        """E-Mail-Adressen dienen zur Anmeldung und gelten nur für ein Konto.

        Eine unveränderte Adresse bleibt erlaubt, damit sich Konten mit
        früher doppelt vergebenen Adressen weiter speichern lassen.
        """

        email = email.strip()[:254]
        current = self.user_by_id(user_id) if user_id is not None else None
        if current and current["email"].strip().casefold() == email.casefold():
            return
        if any(user["id"] != user_id for user in self.users_by_email(email)):
            raise OrgError("Diese E-Mail-Adresse wird bereits von einem anderen Konto verwendet.")

    def create_user(
        self,
        *,
        username: str,
        password_hash: str,
        display_name: str = "",
        email: str = "",
        platform_admin: bool = False,
        actor: str = "",
        first_name: str = "",
        last_name: str = "",
        nickname: str = "",
    ) -> dict:
        if self.user_by_username(username) is not None:
            raise OrgError("Dieser Benutzername ist bereits vergeben.")
        self.ensure_email_free(email)
        first_name = clean_name(first_name, NAME_LIMITS["first_name"])
        last_name = clean_name(last_name, NAME_LIMITS["last_name"])
        values = {
            "username": username,
            "display_name": compose_display_name(first_name, last_name, display_name),
            "first_name": first_name,
            "last_name": last_name,
            "nickname": clean_name(nickname, NAME_LIMITS["nickname"]),
            "email": email.strip()[:254],
            "password_hash": password_hash,
            "platform_admin": platform_admin,
            "active": True,
            "created_at": now_iso(),
        }
        with self.db.engine.begin() as connection:
            new_id = connection.execute(insert(users).values(**values)).inserted_primary_key[0]
        self.audit(actor, "Konto angelegt", username)
        return {"id": new_id, **values}

    def update_user(self, user_id: int, *, actor: str = "", **changes) -> dict:
        current = self.user_by_id(user_id)
        if current is None:
            raise OrgError("Konto nicht gefunden.")
        allowed = {
            "display_name", "email", "password_hash", "platform_admin", "active",
            "last_login_at", "first_name", "last_name", "nickname",
        }
        values = {key: value for key, value in changes.items() if key in allowed}
        for key, limit in NAME_LIMITS.items():
            if key in values:
                values[key] = clean_name(values[key], limit)
        if "first_name" in values or "last_name" in values:
            # Anzeigename folgt dem Namen (Einsätze, Berichte, Protokolle).
            values["display_name"] = compose_display_name(
                values.get("first_name", current.get("first_name", "")),
                values.get("last_name", current.get("last_name", "")),
                values.get("display_name", current.get("display_name", "")),
            )
        if "email" in values:
            self.ensure_email_free(values["email"], user_id)
            values["email"] = values["email"].strip()[:254]
        if values.get("platform_admin") is False or values.get("active") is False:
            self._ensure_other_platform_admin(user_id)
        if values:
            with self.db.engine.begin() as connection:
                connection.execute(update(users).where(users.c.id == user_id).values(**values))
            if set(values) - {"last_login_at"}:
                self.audit(actor, "Konto geändert", current["username"])
        return self.user_by_id(user_id)

    def _ensure_other_platform_admin(self, user_id: int) -> None:
        current = self.user_by_id(user_id)
        if not current or not current["platform_admin"]:
            return
        others = [
            user for user in self.users()
            if user["platform_admin"] and user["active"] and user["id"] != user_id
        ]
        if not others:
            raise OrgError("Mindestens ein Superadmin muss erhalten bleiben.")

    def delete_user(self, user_id: int, *, actor: str = "") -> None:
        current = self.user_by_id(user_id)
        if current is None:
            raise OrgError("Konto nicht gefunden.")
        self._ensure_other_platform_admin(user_id)
        with self.db.engine.begin() as connection:
            connection.execute(delete(users).where(users.c.id == user_id))
        self.audit(actor, "Konto gelöscht", current["username"])

    # -----------------------------------------------------
    # Mitgliedschaften
    # -----------------------------------------------------

    def memberships(self, user_id: int | None = None) -> list[dict]:
        """Ein Eintrag je Konto, Organisation und Rolle (höchste zuerst)."""

        query = select(memberships)
        if user_id is not None:
            query = query.where(memberships.c.user_id == user_id)
        with self.db.engine.connect() as connection:
            rows = [dict(row._mapping) for row in connection.execute(query)]
        rank = {role["key"]: role["position"] for role in self.roles()}
        return sorted(rows, key=lambda item: (
            item["user_id"], item["organization_id"], -rank.get(item["role"], -1),
        ))

    def set_membership(self, user_id: int, organization_id: int, role: str, *, actor: str = "") -> None:
        """Genau eine Rolle in der Organisation (ersetzt vorhandene)."""

        self.set_roles(user_id, organization_id, [role], actor=actor)

    def set_roles(self, user_id: int, organization_id: int, roles, *, actor: str = "") -> None:
        """Alle Rollen eines Kontos in einer Organisation festlegen."""

        wanted = set(roles)
        if not wanted:
            raise OrgError("Mindestens eine Rolle wählen.")
        known = {role["key"]: role for role in self.roles()}
        if wanted - set(known):
            raise OrgError("Unbekannte Rolle.")
        user = self.user_by_id(user_id)
        org = self.organization(organization_id)
        if user is None or org is None:
            raise OrgError("Konto oder Organisation nicht gefunden.")
        for role in wanted:
            check_role(known[role], org)
        here = (
            (memberships.c.user_id == user_id)
            & (memberships.c.organization_id == organization_id)
        )
        with self.db.engine.begin() as connection:
            existing = set(connection.execute(select(memberships.c.role).where(here)).scalars())
            if existing - wanted:
                connection.execute(
                    delete(memberships).where(here, memberships.c.role.in_(existing - wanted))
                )
            for role in wanted - existing:
                connection.execute(
                    insert(memberships).values(
                        user_id=user_id,
                        organization_id=organization_id,
                        role=role,
                    )
                )
        target = f"{user['username']} · {org['name']}"
        for action, changed in (("vergeben", wanted - existing), ("entzogen", existing - wanted)):
            for role in sorted(changed):
                self.audit(
                    actor,
                    f"Rolle {known[role]['name'] if role in known else role} {action}",
                    target,
                    organization_id,
                )

    def remove_membership(self, user_id: int, organization_id: int, *, actor: str = "") -> None:
        user = self.user_by_id(user_id)
        org = self.organization(organization_id)
        with self.db.engine.begin() as connection:
            connection.execute(
                delete(memberships).where(
                    memberships.c.user_id == user_id,
                    memberships.c.organization_id == organization_id,
                )
            )
        if user and org:
            self.audit(actor, "Mitgliedschaft entfernt", f"{user['username']} · {org['name']}", organization_id)

    # -----------------------------------------------------
    # Fernpilotennachweise
    # -----------------------------------------------------

    def qualifications(self, user_id: int | None = None) -> list[dict]:
        query = select(qualifications).order_by(qualifications.c.kind)
        if user_id is not None:
            query = query.where(qualifications.c.user_id == user_id)
        with self.db.engine.connect() as connection:
            rows = connection.execute(query).all()
        result = []
        today = date.today()
        for row in rows:
            item = dict(row._mapping)
            valid_until = item["valid_until"]
            item["valid"] = valid_until is None or valid_until >= today
            item["valid_until"] = valid_until.isoformat() if valid_until else None
            item["label"] = QUALIFICATION_KINDS.get(item["kind"], item["kind"])
            result.append(item)
        return result

    def add_qualification(
        self,
        user_id: int,
        *,
        kind: str,
        reference: str = "",
        valid_until: date | None = None,
        note: str = "",
        actor: str = "",
    ) -> dict:
        if kind not in QUALIFICATION_KINDS:
            raise OrgError("Unbekannte Art des Nachweises.")
        user = self.user_by_id(user_id)
        if user is None:
            raise OrgError("Konto nicht gefunden.")
        values = {
            "user_id": user_id,
            "kind": kind,
            "reference": reference.strip()[:80],
            "valid_until": valid_until,
            "note": note.strip()[:200],
        }
        with self.db.engine.begin() as connection:
            new_id = connection.execute(insert(qualifications).values(**values)).inserted_primary_key[0]
        self.audit(actor, "Nachweis erfasst", f"{user['username']} · {QUALIFICATION_KINDS[kind]}")
        return next(item for item in self.qualifications(user_id) if item["id"] == new_id)

    def qualification(self, qualification_id: int) -> dict | None:
        with self.db.engine.connect() as connection:
            row = connection.execute(
                select(qualifications).where(qualifications.c.id == qualification_id)
            ).first()
        return dict(row._mapping) if row else None

    def delete_qualification(self, qualification_id: int, *, actor: str = "") -> None:
        item = self.qualification(qualification_id)
        if item is None:
            raise OrgError("Nachweis nicht gefunden.")
        with self.db.engine.begin() as connection:
            connection.execute(delete(qualifications).where(qualifications.c.id == qualification_id))
        user = self.user_by_id(item["user_id"])
        self.audit(actor, "Nachweis gelöscht", user["username"] if user else "")

    # -----------------------------------------------------
    # Rollen
    # -----------------------------------------------------

    def roles(self) -> list[dict]:
        """Alle Rollen samt Rechten (zwischengespeichert bis zur Änderung)."""

        cached = self._roles_cache
        if cached and cached[0] == self.revision:
            return cached[1]
        marker = self.revision
        with self.db.engine.connect() as connection:
            rows = connection.execute(select(roles).order_by(roles.c.position, roles.c.name)).all()
            granted = connection.execute(select(role_permissions)).all()
        result = [dict(row._mapping) | {"permissions": {}} for row in rows]
        by_key = {role["key"]: role for role in result}
        for row in granted:
            # Nicht mehr bekannte Module bleiben ohne Wirkung.
            if row.permission in MODULES or row.permission in FLAGS:
                by_key[row.role_key]["permissions"][row.permission] = row.level
        self._roles_cache = (marker, result)
        return result

    def role(self, key: str) -> dict | None:
        return next((role for role in self.roles() if role["key"] == key), None)

    def role_names(self) -> dict[str, str]:
        return {role["key"]: role["name"] for role in self.roles()}

    def role_usage(self) -> dict[str, int]:
        """Je Rolle die Zahl der Konten, denen sie vergeben ist."""

        with self.db.engine.connect() as connection:
            rows = connection.execute(
                select(memberships.c.role, func.count(func.distinct(memberships.c.user_id)))
                .group_by(memberships.c.role)
            ).all()
        return {row[0]: row[1] for row in rows}

    def _check_role_values(self, name: str, kind: str | None, permissions: dict, key: str | None):
        name = " ".join(str(name or "").split())
        if not 2 <= len(name) <= 60:
            raise OrgError("Der Name muss 2 bis 60 Zeichen lang sein.")
        taken = {role["name"].casefold() for role in self.roles() if role["key"] != key}
        if name.casefold() in taken or name.casefold() in {"superadmin", "gast"}:
            raise OrgError("Diesen Rollennamen gibt es schon.")
        if kind and kind not in ORGANIZATION_KINDS:
            raise OrgError("Unbekannte Art der Organisation.")
        try:
            permissions = clean_permissions(permissions)
        except (TypeError, ValueError) as exc:
            raise OrgError(str(exc)) from exc
        return name, kind or None, permissions

    def _store_permissions(self, connection, key: str, permissions: dict) -> None:
        connection.execute(delete(role_permissions).where(role_permissions.c.role_key == key))
        for permission, level in permissions.items():
            connection.execute(insert(role_permissions).values(
                role_key=key, permission=permission, level=level,
            ))

    def create_role(self, *, name: str, permissions: dict, organization_kind: str | None = None,
                    actor: str = "") -> dict:
        with self._lock:
            name, kind, permissions = self._check_role_values(name, organization_kind, permissions, None)
            # Kurzer Schlüssel: memberships.role fasst 16 Zeichen.
            key = f"r_{secrets.token_hex(5)}"
            position = max((role["position"] for role in self.roles()), default=0) + 1
            with self.db.engine.begin() as connection:
                connection.execute(insert(roles).values(
                    key=key, name=name, organization_kind=kind, builtin=False, position=position,
                ))
                self._store_permissions(connection, key, permissions)
            self.audit(actor, "Rolle angelegt", name)
        return self.role(key)

    def update_role(self, key: str, *, actor: str = "", **changes) -> dict:
        with self._lock:
            current = self.role(key)
            if current is None:
                raise OrgError("Rolle nicht gefunden.")
            name, kind, permissions = self._check_role_values(
                changes.get("name", current["name"]),
                changes["organization_kind"] if "organization_kind" in changes
                else current["organization_kind"],
                changes.get("permissions", current["permissions"]),
                key,
            )
            if kind and kind != current["organization_kind"]:
                for item in self.memberships():
                    if item["role"] != key:
                        continue
                    if self.organization(item["organization_id"])["kind"] != kind:
                        raise OrgError(
                            "Die Rolle ist in Organisationen anderer Art vergeben. "
                            "Bitte dort zuerst entziehen."
                        )
            with self.db.engine.begin() as connection:
                connection.execute(
                    update(roles).where(roles.c.key == key)
                    .values(name=name, organization_kind=kind)
                )
                self._store_permissions(connection, key, permissions)
            # Erhöht revision: Die neuen Rechte gelten sofort.
            self.audit(actor, "Rolle geändert", name)
        return self.role(key)

    def delete_role(self, key: str, *, actor: str = "") -> None:
        with self._lock:
            current = self.role(key)
            if current is None:
                raise OrgError("Rolle nicht gefunden.")
            if current["builtin"]:
                raise OrgError("Mitgelieferte Rollen lassen sich ändern, aber nicht löschen.")
            if self.role_usage().get(key):
                raise OrgError("Die Rolle ist noch vergeben. Bitte zuerst bei allen Konten entziehen.")
            with self.db.engine.begin() as connection:
                connection.execute(delete(role_permissions).where(role_permissions.c.role_key == key))
                connection.execute(delete(roles).where(roles.c.key == key))
            self.audit(actor, "Rolle gelöscht", current["name"])

    # -----------------------------------------------------
    # Rechte
    # -----------------------------------------------------

    def scope(self, user: dict, assumed: list[dict] | None = None) -> Scope:
        """Rechte eines Kontos je Organisation.

        ``assumed`` ersetzt die gespeicherten Mitgliedschaften (Simulation).
        """

        scope = Scope(platform_admin=bool(user.get("platform_admin")))
        known = {role["key"]: role for role in self.roles()}
        roots = self.root_ids()
        for item in self.memberships(user["id"]) if assumed is None else assumed:
            role = known.get(item["role"])
            if role is None:
                continue
            at_root = item["organization_id"] in roots
            grants = role_grants(role, at_root=at_root)
            covered = self.descendants([item["organization_id"]])
            for module in MODULES:
                for level in range(grants.get(module, 0)):
                    scope.rights[module][level].update(covered)
            if grants.get("capture"):
                scope.capture |= covered
            scope.server_admin = scope.server_admin or bool(grants.get("server"))
        if scope.platform_admin:
            everything = {org["id"] for org in self.organizations()}
            for levels in scope.rights.values():
                for target in levels:
                    target |= everything
            scope.capture |= everything
            scope.server_admin = True
        return scope

    def effective_role(self, user: dict, assumed: list[dict] | None = None) -> str:
        """Grobe Einordnung für Anzeige und Sitzung (Rechte prüft ``may``)."""

        if user.get("platform_admin"):
            return "superadmin"
        known = {role["key"]: role for role in self.roles()}
        levels = [0]
        capture = False
        for item in self.memberships(user["id"]) if assumed is None else assumed:
            permissions = known.get(item["role"], {}).get("permissions", {})
            levels += [permissions.get(module, 0) for module in MODULES]
            capture = capture or bool(permissions.get("capture"))
        if max(levels) >= MANAGE:
            return "admin"
        if max(levels) >= OPERATE or capture:
            return "operator"
        return "viewer"

    # -----------------------------------------------------
    # Änderungsprotokoll
    # -----------------------------------------------------

    def audit(
        self,
        actor: str,
        action: str,
        target: str = "",
        organization_id: int | None = None,
    ) -> None:
        with self.db.engine.begin() as connection:
            connection.execute(
                insert(audit_log).values(
                    at=now_iso(),
                    actor=(actor or "")[:80],
                    action=action[:60],
                    target=(target or "")[:200],
                    organization_id=organization_id,
                )
            )
        self.bump()

    def audit_entries(self, organization_ids: set[int] | None = None, limit: int = 200) -> list[dict]:
        query = select(audit_log).order_by(audit_log.c.id.desc()).limit(limit)
        if organization_ids is not None:
            query = query.where(audit_log.c.organization_id.in_(organization_ids))
        with self.db.engine.connect() as connection:
            return [dict(row._mapping) for row in connection.execute(query)]
