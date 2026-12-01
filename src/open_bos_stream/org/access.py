"""Wer welche Organisationen, Konten und Rollen verwalten darf.

Regeln (aus Sicht der handelnden Person):

* Organisationen anlegen, ändern, löschen: Recht „verwalten“ in der
  übergeordneten Organisation; eine oberste nur der Superadmin.
* Konten: mit „Benutzer verwalten“ für Konten, deren Mitgliedschaften
  vollständig im eigenen Bereich liegen.
* Niemand vergibt, entzieht oder verwaltet mehr Rechte, als er selbst hat.
* Superadmin-Konten verwaltet nur ein Superadmin.

Verstöße melden ``OrgAccessError`` (403), fehlende Konten
``OrgNotFoundError`` (404); die Abbildung auf HTTP steht in
``api/errors.py``.
"""

from __future__ import annotations

from open_bos_stream.auth.permissions import (
    FLAGS,
    LEVEL_NAMES,
    MANAGE,
    MODULES,
    allowed_orgs,
    capture_orgs,
    has_server,
    is_superadmin,
    may,
)
from open_bos_stream.org.service import OrgService, role_grants


class OrgAccessError(PermissionError):
    """Die handelnde Person darf das nicht."""


class OrgNotFoundError(LookupError):
    """Organisation, Konto oder Nachweis gibt es nicht."""


class OrgAccess:
    """Verwaltungsrechte einer angemeldeten Person."""

    def __init__(self, org: OrgService, user: dict) -> None:
        self.org = org
        self.user = user
        self.platform_admin = is_superadmin(user)

    # -----------------------------------------------------
    # Organisationen
    # -----------------------------------------------------

    def manages(self, module: str, organization_id: int | None) -> bool:
        return self.platform_admin or (
            organization_id is not None and may(self.user, module, MANAGE, organization_id)
        )

    def require_manage(self, module: str, organization_id: int | None) -> None:
        if not self.manages(module, organization_id):
            raise OrgAccessError(
                f"Dafür fehlt das Recht „{MODULES[module]['label']} verwalten“ "
                "in dieser Organisation."
            )

    def require_root_creation(self) -> None:
        if not self.platform_admin:
            raise OrgAccessError("Eine oberste Organisation legt nur ein Superadmin an.")

    def require_organization(self, organization_id: int) -> dict:
        current = self.org.organization(organization_id)
        if current is None:
            raise OrgNotFoundError("Organisation nicht gefunden.")
        return current

    # -----------------------------------------------------
    # Rollen vergeben
    # -----------------------------------------------------

    def missing_rights(self, role_key: str, organization_id: int) -> list[str]:
        """Rechte der Rolle an dieser Stelle, die der handelnden Person fehlen."""

        if self.platform_admin:
            return []
        role = self.org.role(role_key)
        if role is None:
            return []
        grants = role_grants(role, at_root=organization_id in self.org.root_ids())
        missing = [
            f"{MODULES[module]['label']} ({LEVEL_NAMES[level]})"
            for module, level in grants.items()
            if module in MODULES and not may(self.user, module, level, organization_id)
        ]
        captured = capture_orgs(self.user)
        if grants.get("capture") and captured is not None and organization_id not in captured:
            missing.append(FLAGS["capture"]["label"])
        if grants.get("server") and not has_server(self.user):
            missing.append(FLAGS["server"]["label"])
        return missing

    def grantable_roles(self, organization_id: int) -> list[str]:
        if not self.manages("users", organization_id):
            return []
        return [
            role["key"] for role in self.org.roles()
            if not self.missing_rights(role["key"], organization_id)
        ]

    def require_grantable(self, role_keys, organization_id: int) -> None:
        for key in role_keys:
            missing = self.missing_rights(key, organization_id)
            if missing:
                name = self.org.role_names().get(key, key)
                raise OrgAccessError(
                    f"Die Rolle {name} enthält Rechte, die Ihnen hier fehlen: "
                    f"{', '.join(missing)}."
                )

    # -----------------------------------------------------
    # Konten
    # -----------------------------------------------------

    def manage_refusal(self, target: dict) -> str:
        """Leer, wenn das Konto verwaltet werden darf, sonst die Begründung."""

        if self.platform_admin:
            return ""
        own = self.org.memberships(target["id"])
        scope = allowed_orgs(self.user, "users", MANAGE) or set()
        if target["platform_admin"] or not own or any(
            item["organization_id"] not in scope for item in own
        ):
            return (
                "Dieses Konto gehört auch zu Organisationen außerhalb Ihres "
                "Bereichs und wird dort verwaltet."
            )
        if any(self.missing_rights(item["role"], item["organization_id"]) for item in own):
            return "Dieses Konto hat Rechte, die Ihnen fehlen, und wird von höherer Stelle verwaltet."
        return ""

    def require_account(self, user_id: int) -> dict:
        """Ein Konto, das die handelnde Person vollständig verwalten darf."""

        target = self.org.user_by_id(user_id)
        if target is None:
            raise OrgNotFoundError("Konto nicht gefunden.")
        refusal = self.manage_refusal(target)
        if refusal:
            raise OrgAccessError(refusal)
        return target

    def require_member_target(self, user_id: int) -> dict:
        """Konto, dessen Mitgliedschaft in einer Organisation geändert wird."""

        target = self.org.user_by_id(user_id)
        if target is None:
            raise OrgNotFoundError("Konto nicht gefunden.")
        if target["platform_admin"] and not self.platform_admin:
            raise OrgAccessError("Superadmin-Konten verwaltet nur ein Superadmin.")
        return target

    def require_qualification_access(self, user_id: int) -> None:
        """Eigene Nachweise immer, fremde nur bei verwaltbaren Konten."""

        if user_id != self.user.get("user_id"):
            self.require_account(user_id)

    def visible_accounts(self) -> list[dict]:
        scope = allowed_orgs(self.user, "users", MANAGE) or set()
        result = []
        for account in self.org.users():
            own = {item["organization_id"] for item in self.org.memberships(account["id"])}
            if self.platform_admin or own & scope:
                result.append(account)
        return result

    def account_view(self, account: dict) -> dict:
        """Konto für die Verwaltung, mit dem, was die handelnde Person darf."""

        refusal = self.manage_refusal(account)
        return {
            "id": account["id"],
            "username": account["username"],
            "display_name": account["display_name"],
            "first_name": account.get("first_name", ""),
            "last_name": account.get("last_name", ""),
            "nickname": account.get("nickname", ""),
            "email": account["email"],
            "active": bool(account["active"]),
            "platform_admin": bool(account["platform_admin"]),
            "last_login_at": account["last_login_at"],
            "manageable": not refusal,
            "manage_hint": refusal,
            "memberships": [
                {
                    "organization_id": item["organization_id"],
                    "role": item["role"],
                    "editable": may(self.user, "users", MANAGE, item["organization_id"])
                    and not self.missing_rights(item["role"], item["organization_id"]),
                }
                for item in self.org.memberships(account["id"])
            ],
            "qualifications": self.org.qualifications(account["id"]),
        }

    # -----------------------------------------------------
    # Audit
    # -----------------------------------------------------

    def audit_scope(self) -> set[int] | None:
        """Organisationen, deren Audit-Einträge sichtbar sind (None: alle)."""

        if has_server(self.user):
            return None
        return (allowed_orgs(self.user, "organization", MANAGE) or set()) | (
            allowed_orgs(self.user, "users", MANAGE) or set()
        )


def own_rights(org: OrgService, stored: dict) -> list[dict]:
    """Je Organisation mit eigener Rolle, was dort gilt (samt Ererbtem)."""

    scope = org.scope(stored)
    names = {item["id"]: item["short_name"] or item["name"] for item in org.organizations()}
    result = []
    for organization_id in dict.fromkeys(
        item["organization_id"] for item in org.memberships(stored["id"])
    ):
        granted = []
        for module, data in MODULES.items():
            level = next(
                (level for level in (3, 2, 1) if organization_id in scope.orgs(module, level)), 0
            )
            if level:
                granted.append(f"{data['label']}: {LEVEL_NAMES[level]}")
        if organization_id in scope.capture:
            granted.append(FLAGS["capture"]["label"])
        if scope.server_admin and organization_id in org.root_ids():
            granted.append(FLAGS["server"]["label"])
        result.append({"organization_name": names.get(organization_id, "?"), "rights": granted})
    return result
