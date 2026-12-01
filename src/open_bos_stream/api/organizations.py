"""Verwaltung von Organisationen, Konten, Rollen und Fernpilotennachweisen.

Rechte:
* Organisationen sehen alle Angemeldeten (Namen für Auswahllisten).
* Anlegen, Ändern, Löschen: Recht „Organisation verwalten“ in der
  übergeordneten Organisation, die oberste nur der Superadmin.
* Konten: Mit „Benutzer verwalten“ für Konten, deren Mitgliedschaften
  vollständig im eigenen Bereich liegen. Rollen nur im eigenen Bereich.
* Niemand vergibt, entzieht oder verwaltet mehr Rechte, als er selbst hat.
* Rollen legt nur ein Superadmin an; Superadmin-Konten verwaltet nur er.
"""

from __future__ import annotations

import secrets
from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from open_bos_stream.auth.identity import audit_name
from open_bos_stream.api.deps import current_user, org_service
from open_bos_stream.auth.middleware import secure_cookies
from open_bos_stream.auth.password_links import INVITE, RESET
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
from open_bos_stream.auth.roles import SUPERADMIN, VIEWER, need
from open_bos_stream.auth.service import AuthError
from open_bos_stream.core.container import (
    account_mail_service,
    auth_service,
    config as runtime_config,
    login_rate_limiter,
    server_event_log,
)
from open_bos_stream.core.models import EMAIL_ADDRESS_PATTERN
from open_bos_stream.notifications.mailer import MailDeliveryError
from open_bos_stream.db.schema import (
    ORGANIZATION_KINDS,
    ORGANIZATION_PARENT_KINDS,
    QUALIFICATION_KINDS,
)
from open_bos_stream.org.service import OrgError, role_grants


router = APIRouter(prefix="/api/org", tags=["organisation"])


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    short_name: str = Field(default="", max_length=40)
    kind: str
    parent_id: int | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    short_name: str | None = Field(default=None, max_length=40)
    kind: str | None = None
    parent_id: int | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    archived: bool | None = None


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    # Leer bei Einladung per E-Mail: Das Konto setzt sein Passwort selbst.
    password: str = Field(default="", max_length=1024)
    invite: bool = False
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    nickname: str = Field(default="", max_length=40)
    display_name: str = Field(default="", max_length=80)
    email: str = Field(default="", max_length=254)
    organization_id: int
    role: str = "viewer"


class UserUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=60)
    last_name: str | None = Field(default=None, min_length=1, max_length=60)
    nickname: str | None = Field(default=None, max_length=40)
    display_name: str | None = Field(default=None, max_length=80)
    email: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, min_length=10, max_length=1024)
    active: bool | None = None
    platform_admin: bool | None = None


class MembershipUpdate(BaseModel):
    # "roles" legt alle Rollen in der Organisation fest; "role" genau eine.
    role: str | None = None
    roles: list[str] | None = Field(default=None, max_length=8)


class RoleCreate(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    organization_kind: str | None = Field(default=None, max_length=40)
    permissions: dict[str, int] = Field(default_factory=dict)


class RoleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    organization_kind: str | None = Field(default=None, max_length=40)
    permissions: dict[str, int] | None = None


class QualificationCreate(BaseModel):
    kind: str
    reference: str = Field(default="", max_length=80)
    valid_until: date | None = None
    note: str = Field(default="", max_length=200)


# ---------------------------------------------------------
# Hilfen
# ---------------------------------------------------------

def _actor(request: Request) -> str:
    return audit_name(current_user(request))


def _is_platform_admin(request: Request) -> bool:
    return is_superadmin(current_user(request))


def _require_manage(request: Request, module: str, organization_id: int | None) -> None:
    if _is_platform_admin(request):
        return
    if organization_id is None or not may(current_user(request), module, MANAGE, organization_id):
        raise HTTPException(
            status_code=403,
            detail=f"Dafür fehlt das Recht „{MODULES[module]['label']} verwalten“ "
            "in dieser Organisation.",
        )


def _missing_rights(request: Request, role_key: str, organization_id: int) -> list[str]:
    """Rechte der Rolle an dieser Stelle, die dem Handelnden selbst fehlen."""

    user = current_user(request)
    if _is_platform_admin(request):
        return []
    org = org_service()
    role = org.role(role_key)
    if role is None:
        return []
    grants = role_grants(role, at_root=organization_id in org.root_ids())
    missing = [
        f"{MODULES[module]['label']} ({LEVEL_NAMES[level]})"
        for module, level in grants.items()
        if module in MODULES and not may(user, module, level, organization_id)
    ]
    captured = capture_orgs(user)
    if grants.get("capture") and captured is not None and organization_id not in captured:
        missing.append(FLAGS["capture"]["label"])
    if grants.get("server") and not has_server(user):
        missing.append(FLAGS["server"]["label"])
    return missing


def _require_grantable(request: Request, role_keys, organization_id: int) -> None:
    for key in role_keys:
        missing = _missing_rights(request, key, organization_id)
        if missing:
            name = org_service().role_names().get(key, key)
            raise HTTPException(
                status_code=403,
                detail=f"Die Rolle {name} enthält Rechte, die Ihnen hier fehlen: "
                f"{', '.join(missing)}.",
            )


def _manage_refusal(request: Request, target: dict) -> str:
    """Leer, wenn das Konto verwaltet werden darf, sonst die Begründung."""

    if _is_platform_admin(request):
        return ""
    own = org_service().memberships(target["id"])
    scope = allowed_orgs(current_user(request), "users", MANAGE) or set()
    if target["platform_admin"] or not own or any(
        item["organization_id"] not in scope for item in own
    ):
        return (
            "Dieses Konto gehört auch zu Organisationen außerhalb Ihres "
            "Bereichs und wird dort verwaltet."
        )
    if any(_missing_rights(request, item["role"], item["organization_id"]) for item in own):
        return "Dieses Konto hat Rechte, die Ihnen fehlen, und wird von höherer Stelle verwaltet."
    return ""


def _require_account(request: Request, user_id: int) -> dict:
    target = org_service().user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden.")
    refusal = _manage_refusal(request, target)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    return target


def _org_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


def _public_user(request: Request, user: dict) -> dict:
    org = org_service()
    refusal = _manage_refusal(request, user)
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "first_name": user.get("first_name", ""),
        "last_name": user.get("last_name", ""),
        "nickname": user.get("nickname", ""),
        "email": user["email"],
        "active": bool(user["active"]),
        "platform_admin": bool(user["platform_admin"]),
        "last_login_at": user["last_login_at"],
        "manageable": not refusal,
        "manage_hint": refusal,
        "memberships": [
            {
                "organization_id": item["organization_id"],
                "role": item["role"],
                "editable": may(current_user(request), "users", MANAGE, item["organization_id"])
                and not _missing_rights(request, item["role"], item["organization_id"]),
            }
            for item in org.memberships(user["id"])
        ],
        "qualifications": org.qualifications(user["id"]),
    }


# ---------------------------------------------------------
# Stammdaten
# ---------------------------------------------------------

@router.get("/meta", dependencies=[VIEWER])
def meta() -> dict:
    roles = org_service().roles()
    return {
        "organization_kinds": ORGANIZATION_KINDS,
        "parent_kinds": ORGANIZATION_PARENT_KINDS,
        "roles": {role["key"]: role["name"] for role in roles},
        "role_kinds": {role["key"]: role["organization_kind"] for role in roles},
        # Reihenfolge für Listen: höhere Zahl zuerst.
        "role_ranks": {role["key"]: role["position"] for role in roles},
        "account_mails": account_mail_service.available,
        "qualification_kinds": QUALIFICATION_KINDS,
    }


# ---------------------------------------------------------
# Rollen
# ---------------------------------------------------------

def _role_data() -> dict:
    org = org_service()
    usage = org.role_usage()
    return {
        "roles": [role | {"accounts": usage.get(role["key"], 0)} for role in org.roles()],
        "modules": [
            {
                "key": key,
                "label": module["label"],
                "levels": [
                    {"level": level, "label": LEVEL_NAMES[level], "hint": hint}
                    for level, hint in module["levels"].items()
                ],
            }
            for key, module in MODULES.items()
        ],
        "flags": [{"key": key, **flag} for key, flag in FLAGS.items()],
        "organization_kinds": ORGANIZATION_KINDS,
    }


@router.get("/roles", dependencies=[SUPERADMIN])
def list_roles() -> dict:
    return _role_data()


@router.post("/roles", dependencies=[SUPERADMIN])
def create_role(payload: RoleCreate, request: Request) -> dict:
    try:
        created = org_service().create_role(
            name=payload.name,
            organization_kind=payload.organization_kind,
            permissions=payload.permissions,
            actor=_actor(request),
        )
    except OrgError as exc:
        raise _org_error(exc) from exc
    server_event_log.record("info", f"🔑 Rolle angelegt: {created['name']}", actor=_actor(request))
    return {"success": True, "role": created, **_role_data()}


@router.patch("/roles/{role_key}", dependencies=[SUPERADMIN])
def update_role(role_key: str, payload: RoleUpdate, request: Request) -> dict:
    try:
        updated = org_service().update_role(
            role_key, actor=_actor(request), **payload.model_dump(exclude_unset=True)
        )
    except OrgError as exc:
        raise _org_error(exc) from exc
    server_event_log.record("warning", f"🔑 Rolle geändert: {updated['name']}", actor=_actor(request))
    return {"success": True, "role": updated, **_role_data()}


@router.delete("/roles/{role_key}", dependencies=[SUPERADMIN])
def delete_role(role_key: str, request: Request) -> dict:
    name = org_service().role_names().get(role_key, role_key)
    try:
        org_service().delete_role(role_key, actor=_actor(request))
    except OrgError as exc:
        raise _org_error(exc) from exc
    server_event_log.record("info", f"🔑 Rolle gelöscht: {name}", actor=_actor(request))
    return {"success": True, **_role_data()}


@router.get("/organizations", dependencies=[VIEWER])
def list_organizations(request: Request) -> dict:
    org = org_service()
    user = current_user(request)
    platform = _is_platform_admin(request)
    # Konten zählen, nicht Rollen.
    members: dict[int, set[int]] = {}
    for item in org.memberships():
        members.setdefault(item["organization_id"], set()).add(item["user_id"])
    sources: dict[int, list[dict]] = {}
    for source in runtime_config.sources:
        if source.organization_id is not None:
            sources.setdefault(source.organization_id, []).append({
                "name": source.name,
                "drone_type": source.drone_type,
                "enabled": source.enabled,
            })
    keys = [role["key"] for role in org.roles()]

    def manages(module: str, organization_id: int | None) -> bool:
        return platform or (organization_id is not None and may(user, module, MANAGE, organization_id))

    return {
        "organizations": [
            {
                **item,
                "kind_label": ORGANIZATION_KINDS.get(item["kind"], item["kind"]),
                "can_admin": manages("organization", item["id"]),
                "can_manage_children": manages("organization", item["id"]),
                "can_edit": manages("organization", item["parent_id"]),
                "can_manage_users": manages("users", item["id"]),
                # Rollen, die dieses Konto hier vergeben darf.
                "grantable_roles": [
                    key for key in keys if not _missing_rights(request, key, item["id"])
                ] if manages("users", item["id"]) else [],
                "member_count": len(members.get(item["id"], ())),
                "source_count": len(sources.get(item["id"], ())),
                # Namen und Typen nur, wo das Konto die Drohnen auch sieht.
                "drones": (
                    sources.get(item["id"], [])
                    if may(user, "drones", 1, item["id"]) else []
                ),
            }
            for item in org.organizations()
        ],
    }


@router.post("/organizations", dependencies=[need(("organization", MANAGE))])
def create_organization(payload: OrganizationCreate, request: Request) -> dict:
    if payload.parent_id is None:
        if not _is_platform_admin(request):
            raise HTTPException(
                status_code=403,
                detail="Eine oberste Organisation legt nur ein Superadmin an.",
            )
    else:
        _require_manage(request, "organization", payload.parent_id)
    try:
        created = org_service().create_organization(
            name=payload.name,
            short_name=payload.short_name,
            kind=payload.kind,
            parent_id=payload.parent_id,
            latitude=payload.latitude,
            longitude=payload.longitude,
            actor=_actor(request),
            allow_root=payload.parent_id is None,
        )
    except OrgError as exc:
        raise _org_error(exc) from exc
    server_event_log.record(
        "info",
        f"🏢 Organisation angelegt: {created['name']}",
        actor=_actor(request),
        organization_id=created["id"],
    )
    return {"success": True, "organization": created}


@router.patch("/organizations/{organization_id}", dependencies=[need(("organization", MANAGE))])
def update_organization(
    organization_id: int,
    payload: OrganizationUpdate,
    request: Request,
) -> dict:
    org = org_service()
    current = org.organization(organization_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Organisation nicht gefunden.")
    changes = payload.model_dump(exclude_unset=True)
    # Name, Kurzname und Standort darf auch der Admin der Organisation selbst
    # ändern; Art, Einordnung und Archivierung nur die Ebene darüber.
    structural = {"kind", "parent_id", "archived"} & set(changes)
    if structural:
        _require_manage(request, "organization", current["parent_id"])
        if "parent_id" in changes:
            _require_manage(request, "organization", changes["parent_id"])
    else:
        _require_manage(request, "organization", organization_id)
    try:
        updated = org.update_organization(
            organization_id,
            actor=_actor(request),
            **changes,
        )
    except OrgError as exc:
        raise _org_error(exc) from exc
    return {"success": True, "organization": updated}


@router.delete("/organizations/{organization_id}", dependencies=[need(("organization", MANAGE))])
def delete_organization(organization_id: int, request: Request) -> dict:
    org = org_service()
    current = org.organization(organization_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Organisation nicht gefunden.")
    _require_manage(request, "organization", current["parent_id"])
    if any(source.organization_id == organization_id for source in runtime_config.sources):
        raise HTTPException(
            status_code=409,
            detail="Der Organisation sind noch Drohnen zugeordnet.",
        )
    try:
        org.delete_organization(organization_id, actor=_actor(request))
    except OrgError as exc:
        raise _org_error(exc) from exc
    server_event_log.record(
        "info",
        f"🏢 Organisation gelöscht: {current['name']}",
        actor=_actor(request),
        organization_id=current["parent_id"],
    )
    return {"success": True}


# ---------------------------------------------------------
# Konten
# ---------------------------------------------------------

@router.get("/users", dependencies=[need(("users", MANAGE))])
def list_users(request: Request) -> dict:
    org = org_service()
    platform = _is_platform_admin(request)
    scope = allowed_orgs(current_user(request), "users", MANAGE) or set()
    visible = []
    for user in org.users():
        own = {item["organization_id"] for item in org.memberships(user["id"])}
        if platform or own & scope:
            visible.append(_public_user(request, user))
    return {"users": visible}


@router.post("/users", dependencies=[need(("users", MANAGE))])
def create_user(payload: UserCreate, request: Request) -> dict:
    _require_manage(request, "users", payload.organization_id)
    if org_service().role(payload.role) is None:
        raise HTTPException(status_code=422, detail="Unbekannte Rolle.")
    _require_grantable(request, [payload.role], payload.organization_id)
    password = payload.password
    if payload.invite:
        if not account_mail_service.available:
            raise HTTPException(status_code=409, detail="Konto-E-Mails sind nicht eingerichtet.")
        if not EMAIL_ADDRESS_PATTERN.match(payload.email.strip()):
            raise HTTPException(status_code=422, detail="Für die Einladung fehlt eine gültige E-Mail-Adresse.")
        # Unbekannter Platzhalter, bis das Konto selbst eines setzt.
        password = secrets.token_urlsafe(32)
    elif len(password) < 10:
        raise HTTPException(status_code=422, detail="Das Passwort muss mindestens 10 Zeichen haben.")
    try:
        created = auth_service.create_user(
            payload.username,
            password,
            payload.role,
            organization_id=payload.organization_id,
            display_name=payload.display_name,
            email=payload.email,
            actor=_actor(request),
            first_name=payload.first_name,
            last_name=payload.last_name,
            nickname=payload.nickname,
        )
    except AuthError as exc:
        raise _org_error(exc) from exc
    server_event_log.record(
        "info",
        f"👤 Konto angelegt: {created['username']}",
        actor=_actor(request),
        organization_id=payload.organization_id,
    )
    # Das Konto besteht auch bei Versandfehler; der Link lässt sich nachsenden.
    mail_error = ""
    if payload.invite:
        try:
            account_mail_service.send_link(created["user_id"], INVITE)
        except MailDeliveryError as exc:
            mail_error = str(exc)
    return {
        "success": True,
        "invited": payload.invite and not mail_error,
        "mail_error": mail_error,
        "user": _public_user(request, org_service().user_by_id(created["user_id"])),
    }


@router.post("/users/{user_id}/password-link", dependencies=[need(("users", MANAGE))])
def send_password_link(user_id: int, request: Request) -> dict:
    """Einladung (noch nie angemeldet) bzw. Reset-Link an das Konto senden."""

    target = _require_account(request, user_id)
    try:
        account_mail_service.send_link(user_id, RESET if target["last_login_at"] else INVITE)
    except MailDeliveryError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    org_service().audit(_actor(request), "Passwort-Link gesendet", target["username"])
    return {"success": True}


@router.patch("/users/{user_id}", dependencies=[need(("users", MANAGE))])
def update_user(user_id: int, payload: UserUpdate, request: Request) -> dict:
    target = _require_account(request, user_id)
    changes = payload.model_dump(exclude_unset=True)
    if "platform_admin" in changes and not _is_platform_admin(request):
        raise HTTPException(
            status_code=403,
            detail="Die Superadmin-Rolle vergibt nur ein Superadmin.",
        )
    if changes.get("active") is False and target["id"] == current_user(request).get("user_id"):
        raise HTTPException(status_code=409, detail="Das eigene Konto lässt sich nicht sperren.")
    password = changes.pop("password", None)
    try:
        if changes.get("email") is not None:
            org_service().ensure_email_free(changes["email"], user_id)
        if password:
            auth_service.set_password(user_id, password, actor=_actor(request))
        if changes:
            org_service().update_user(user_id, actor=_actor(request), **changes)
    except (AuthError, OrgError) as exc:
        raise _org_error(exc) from exc
    _mail_account_changes(target, password_changed=bool(password))
    return {"success": True, "user": _public_user(request, org_service().user_by_id(user_id))}


@router.delete("/users/{user_id}", dependencies=[need(("users", MANAGE))])
def delete_user(user_id: int, request: Request) -> dict:
    target = _require_account(request, user_id)
    if target["id"] == current_user(request).get("user_id"):
        raise HTTPException(status_code=409, detail="Das eigene Konto kann nicht gelöscht werden.")
    try:
        org_service().delete_user(user_id, actor=_actor(request))
    except OrgError as exc:
        raise _org_error(exc) from exc
    server_event_log.record("info", f"👤 Konto gelöscht: {target['username']}", actor=_actor(request))
    return {"success": True}


@router.put("/users/{user_id}/memberships/{organization_id}", dependencies=[need(("users", MANAGE))])
def set_membership(
    user_id: int,
    organization_id: int,
    payload: MembershipUpdate,
    request: Request,
) -> dict:
    _require_manage(request, "users", organization_id)
    org = org_service()
    target = org.user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden.")
    if target["platform_admin"] and not _is_platform_admin(request):
        raise HTTPException(status_code=403, detail="Superadmin-Konten verwaltet nur ein Superadmin.")
    try:
        roles = payload.roles if payload.roles is not None else [payload.role or ""]
        current = {
            item["role"] for item in org.memberships(user_id)
            if item["organization_id"] == organization_id
        }
        # Vergeben wie entziehen: nur Rollen, deren Rechte man selbst hat.
        _require_grantable(request, current ^ set(roles), organization_id)
        org.set_roles(user_id, organization_id, roles, actor=_actor(request))
    except OrgError as exc:
        raise _org_error(exc) from exc
    return {"success": True, "user": _public_user(request, org.user_by_id(user_id))}


@router.delete("/users/{user_id}/memberships/{organization_id}", dependencies=[need(("users", MANAGE))])
def remove_membership(user_id: int, organization_id: int, request: Request) -> dict:
    _require_manage(request, "users", organization_id)
    org = org_service()
    target = org.user_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Konto nicht gefunden.")
    if target["platform_admin"] and not _is_platform_admin(request):
        raise HTTPException(status_code=403, detail="Superadmin-Konten verwaltet nur ein Superadmin.")
    _require_grantable(request, [
        item["role"] for item in org.memberships(user_id)
        if item["organization_id"] == organization_id
    ], organization_id)
    org.remove_membership(user_id, organization_id, actor=_actor(request))
    return {"success": True, "user": _public_user(request, org.user_by_id(user_id))}


def _mail_account_changes(before: dict, *, password_changed: bool) -> None:
    """Betroffene über Passwort- und Adressänderungen informieren."""

    after = org_service().user_by_id(before["id"])
    previous = before["email"].strip()
    if previous and previous.casefold() != after["email"].strip().casefold():
        account_mail_service.email_changed(before["id"], previous)
    if password_changed:
        account_mail_service.password_changed(before["id"])


# ---------------------------------------------------------
# Fernpilotennachweise
# ---------------------------------------------------------

def _require_qualification_access(request: Request, user_id: int) -> None:
    if user_id == current_user(request).get("user_id"):
        return
    _require_account(request, user_id)


@router.post("/users/{user_id}/qualifications", dependencies=[VIEWER])
def add_qualification(
    user_id: int,
    payload: QualificationCreate,
    request: Request,
) -> dict:
    _require_qualification_access(request, user_id)
    try:
        item = org_service().add_qualification(
            user_id,
            kind=payload.kind,
            reference=payload.reference,
            valid_until=payload.valid_until,
            note=payload.note,
            actor=_actor(request),
        )
    except OrgError as exc:
        raise _org_error(exc) from exc
    return {"success": True, "qualification": item}


@router.delete("/qualifications/{qualification_id}", dependencies=[VIEWER])
def delete_qualification(qualification_id: int, request: Request) -> dict:
    org = org_service()
    item = org.qualification(qualification_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Nachweis nicht gefunden.")
    _require_qualification_access(request, item["user_id"])
    org.delete_qualification(qualification_id, actor=_actor(request))
    return {"success": True}


# ---------------------------------------------------------
# Eigenes Konto
# ---------------------------------------------------------

class OwnAccountUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=60)
    last_name: str | None = Field(default=None, min_length=1, max_length=60)
    nickname: str | None = Field(default=None, max_length=40)
    display_name: str | None = Field(default=None, max_length=80)
    email: str | None = Field(default=None, max_length=254)
    current_password: str | None = Field(default=None, max_length=1024)
    new_password: str | None = Field(default=None, min_length=10, max_length=1024)


def _own_rights(org, stored: dict) -> list[dict]:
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


def _own_account(org, stored: dict) -> dict:
    names = {
        item["id"]: item["short_name"] or item["name"]
        for item in org.organizations()
    }
    labels = org.role_names()
    return {
        "id": stored["id"],
        "username": stored["username"],
        "display_name": stored["display_name"],
        "first_name": stored.get("first_name", ""),
        "last_name": stored.get("last_name", ""),
        "nickname": stored.get("nickname", ""),
        "email": stored["email"],
        "platform_admin": bool(stored.get("platform_admin")),
        # Die Adresse setzt das Passwort zurück, ändern also nur mit Passwort.
        "email_needs_password": account_mail_service.available,
        "created_at": stored.get("created_at"),
        "last_login_at": stored.get("last_login_at"),
        "memberships": [
            item | {
                "organization_name": names.get(item["organization_id"], "?"),
                "role_label": labels.get(item["role"], item["role"]),
            }
            for item in org.memberships(stored["id"])
        ],
        "qualifications": org.qualifications(stored["id"]),
        "rights": _own_rights(org, stored),
    }


def _verify_current_password(request: Request, stored: dict, password: str | None) -> None:
    """Mit Anmeldesperre, damit sich das Passwort nicht erraten lässt."""

    client_ip = request.client.host if request.client else "unknown"
    retry_after = login_rate_limiter.retry_after(stored["username"], client_ip)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Fehlversuche. Bitte später erneut versuchen.",
            headers={"Retry-After": str(retry_after)},
        )
    if not auth_service._verify_password(password or "", stored["password_hash"]):
        login_rate_limiter.record_failure(stored["username"], client_ip)
        raise HTTPException(status_code=403, detail="Das bisherige Passwort ist falsch.")
    login_rate_limiter.record_success(stored["username"], client_ip)


@router.get("/me", dependencies=[VIEWER])
def me(request: Request) -> dict:
    org = org_service()
    stored = org.user_by_id(current_user(request).get("user_id") or 0)
    if stored is None:
        raise HTTPException(status_code=404, detail="Kein persönliches Konto.")
    return {"user": _own_account(org, stored)}


@router.patch("/me", dependencies=[VIEWER])
def update_me(payload: OwnAccountUpdate, request: Request, response: Response) -> dict:
    org = org_service()
    stored = org.user_by_id(current_user(request).get("user_id") or 0)
    if stored is None:
        raise HTTPException(status_code=404, detail="Kein persönliches Konto.")
    changes = {}
    if payload.display_name is not None:
        changes["display_name"] = " ".join(payload.display_name.split())
    for key in ("first_name", "last_name", "nickname"):
        value = getattr(payload, key)
        if value is not None:
            if key != "nickname" and not value.strip():
                raise HTTPException(status_code=422, detail="Vor- und Nachname dürfen nicht leer sein.")
            changes[key] = value
    if payload.email is not None:
        email = payload.email.strip()
        if email and not EMAIL_ADDRESS_PATTERN.match(email):
            raise HTTPException(status_code=422, detail="Ungültige E-Mail-Adresse.")
        try:
            org.ensure_email_free(email, stored["id"])
        except OrgError as exc:
            raise _org_error(exc) from exc
        if account_mail_service.available and email.casefold() != stored["email"].strip().casefold():
            _verify_current_password(request, stored, payload.current_password)
        changes["email"] = email
    password_changed = False
    if payload.new_password:
        _verify_current_password(request, stored, payload.current_password)
        if payload.new_password == payload.current_password:
            raise HTTPException(status_code=422, detail="Das neue Passwort muss sich vom bisherigen unterscheiden.")
        if payload.new_password.strip().lower() == stored["username"]:
            raise HTTPException(status_code=422, detail="Das Passwort darf nicht dem Benutzernamen entsprechen.")
        auth_service.set_password(stored["id"], payload.new_password, actor=stored["username"])
        password_changed = True
    if changes:
        org.update_user(stored["id"], actor=stored["username"], **changes)
    _mail_account_changes(stored, password_changed=password_changed)
    if password_changed:
        # Andere Sitzungen enden mit dem alten Passwort; diese bleibt bestehen.
        session = auth_service._session_user(org.user_by_id(stored["id"]))
        response.set_cookie(
            auth_service.COOKIE_NAME,
            auth_service.create_token(session),
            max_age=auth_service.SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=secure_cookies(request),
            path="/",
        )
    return {
        "success": True,
        "password_changed": password_changed,
        "user": _own_account(org, org.user_by_id(stored["id"])),
    }


@router.get("/audit", dependencies=[need(("organization", MANAGE), ("users", MANAGE))])
def audit(request: Request) -> dict:
    user = current_user(request)
    scope = None
    if not has_server(user):
        scope = (allowed_orgs(user, "organization", MANAGE) or set()) | (
            allowed_orgs(user, "users", MANAGE) or set()
        )
    return {"entries": org_service().audit_entries(scope)}
