"""Verwaltung von Organisationen, Konten, Rollen und Fernpilotennachweisen.

Rechte:
* Organisationen sehen alle Angemeldeten (Namen für Auswahllisten).
* Anlegen, Ändern, Löschen: Recht „Organisation verwalten“ in der
  übergeordneten Organisation, die oberste nur der Superadmin.
* Konten: Mit „Benutzer verwalten“ für Konten, deren Mitgliedschaften
  vollständig im eigenen Bereich liegen. Rollen nur im eigenen Bereich.
* Niemand vergibt, entzieht oder verwaltet mehr Rechte, als er selbst hat.
* Rollen legt nur ein Superadmin an; Superadmin-Konten verwaltet nur er.

Die Regeln selbst stehen in ``org/access.py``; Verstöße werden in
``api/errors.py`` zu 403/404, Konflikte mit dem Bestand zu 409.
"""

from __future__ import annotations

import secrets
from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from open_bos_stream.api.deps import (
    Access,
    AccountMails,
    Auth,
    Config,
    EventLog,
    Orgs,
    RateLimiter,
    User,
)
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.middleware import secure_cookies
from open_bos_stream.auth.password_links import INVITE, RESET
from open_bos_stream.auth.permissions import FLAGS, LEVEL_NAMES, MANAGE, MODULES, may
from open_bos_stream.auth.roles import SUPERADMIN, VIEWER, need
from open_bos_stream.core.models import EMAIL_ADDRESS_PATTERN
from open_bos_stream.db.schema import (
    ORGANIZATION_KINDS,
    ORGANIZATION_PARENT_KINDS,
    QUALIFICATION_KINDS,
)
from open_bos_stream.notifications.mailer import MailDeliveryError
from open_bos_stream.org.access import OrgNotFoundError, own_rights
from open_bos_stream.org.service import OrgService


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


class OwnAccountUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=60)
    last_name: str | None = Field(default=None, min_length=1, max_length=60)
    nickname: str | None = Field(default=None, max_length=40)
    display_name: str | None = Field(default=None, max_length=80)
    email: str | None = Field(default=None, max_length=254)
    current_password: str | None = Field(default=None, max_length=1024)
    new_password: str | None = Field(default=None, min_length=10, max_length=1024)


# ---------------------------------------------------------
# Stammdaten
# ---------------------------------------------------------

@router.get("/meta", dependencies=[VIEWER])
def meta(org: Orgs, mails: AccountMails) -> dict:
    roles = org.roles()
    return {
        "organization_kinds": ORGANIZATION_KINDS,
        "parent_kinds": ORGANIZATION_PARENT_KINDS,
        "roles": {role["key"]: role["name"] for role in roles},
        "role_kinds": {role["key"]: role["organization_kind"] for role in roles},
        # Reihenfolge für Listen: höhere Zahl zuerst.
        "role_ranks": {role["key"]: role["position"] for role in roles},
        "account_mails": mails.available,
        "qualification_kinds": QUALIFICATION_KINDS,
    }


# ---------------------------------------------------------
# Rollen
# ---------------------------------------------------------

def _role_data(org: OrgService) -> dict:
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
def list_roles(org: Orgs) -> dict:
    return _role_data(org)


@router.post("/roles", dependencies=[SUPERADMIN])
def create_role(payload: RoleCreate, user: User, org: Orgs, events: EventLog) -> dict:
    created = org.create_role(
        name=payload.name,
        organization_kind=payload.organization_kind,
        permissions=payload.permissions,
        actor=audit_name(user),
    )
    events.record("info", f"🔑 Rolle angelegt: {created['name']}", actor=audit_name(user))
    return {"success": True, "role": created, **_role_data(org)}


@router.patch("/roles/{role_key}", dependencies=[SUPERADMIN])
def update_role(role_key: str, payload: RoleUpdate, user: User, org: Orgs, events: EventLog) -> dict:
    updated = org.update_role(
        role_key, actor=audit_name(user), **payload.model_dump(exclude_unset=True)
    )
    events.record("warning", f"🔑 Rolle geändert: {updated['name']}", actor=audit_name(user))
    return {"success": True, "role": updated, **_role_data(org)}


@router.delete("/roles/{role_key}", dependencies=[SUPERADMIN])
def delete_role(role_key: str, user: User, org: Orgs, events: EventLog) -> dict:
    name = org.role_names().get(role_key, role_key)
    org.delete_role(role_key, actor=audit_name(user))
    events.record("info", f"🔑 Rolle gelöscht: {name}", actor=audit_name(user))
    return {"success": True, **_role_data(org)}


# ---------------------------------------------------------
# Organisationen
# ---------------------------------------------------------

@router.get("/organizations", dependencies=[VIEWER])
def list_organizations(user: User, org: Orgs, access: Access, config: Config) -> dict:
    # Konten zählen, nicht Rollen.
    members: dict[int, set[int]] = {}
    for item in org.memberships():
        members.setdefault(item["organization_id"], set()).add(item["user_id"])
    sources: dict[int, list[dict]] = {}
    for source in config.sources:
        if source.organization_id is not None:
            sources.setdefault(source.organization_id, []).append({
                "name": source.name,
                "drone_type": source.drone_type,
                "enabled": source.enabled,
            })
    return {
        "organizations": [
            {
                **item,
                "kind_label": ORGANIZATION_KINDS.get(item["kind"], item["kind"]),
                "can_admin": access.manages("organization", item["id"]),
                "can_manage_children": access.manages("organization", item["id"]),
                "can_edit": access.manages("organization", item["parent_id"]),
                "can_manage_users": access.manages("users", item["id"]),
                # Rollen, die dieses Konto hier vergeben darf.
                "grantable_roles": access.grantable_roles(item["id"]),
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
def create_organization(
    payload: OrganizationCreate, user: User, org: Orgs, access: Access, events: EventLog,
) -> dict:
    if payload.parent_id is None:
        access.require_root_creation()
    else:
        access.require_manage("organization", payload.parent_id)
    created = org.create_organization(
        name=payload.name,
        short_name=payload.short_name,
        kind=payload.kind,
        parent_id=payload.parent_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
        actor=audit_name(user),
        allow_root=payload.parent_id is None,
    )
    events.record(
        "info",
        f"🏢 Organisation angelegt: {created['name']}",
        actor=audit_name(user),
        organization_id=created["id"],
    )
    return {"success": True, "organization": created}


@router.patch("/organizations/{organization_id}", dependencies=[need(("organization", MANAGE))])
def update_organization(
    organization_id: int, payload: OrganizationUpdate, user: User, org: Orgs, access: Access,
) -> dict:
    current = access.require_organization(organization_id)
    changes = payload.model_dump(exclude_unset=True)
    # Name, Kurzname und Standort darf auch der Admin der Organisation selbst
    # ändern; Art, Einordnung und Archivierung nur die Ebene darüber.
    structural = {"kind", "parent_id", "archived"} & set(changes)
    if structural:
        access.require_manage("organization", current["parent_id"])
        if "parent_id" in changes:
            access.require_manage("organization", changes["parent_id"])
    else:
        access.require_manage("organization", organization_id)
    updated = org.update_organization(organization_id, actor=audit_name(user), **changes)
    return {"success": True, "organization": updated}


@router.delete("/organizations/{organization_id}", dependencies=[need(("organization", MANAGE))])
def delete_organization(
    organization_id: int, user: User, org: Orgs, access: Access, config: Config, events: EventLog,
) -> dict:
    current = access.require_organization(organization_id)
    access.require_manage("organization", current["parent_id"])
    if any(source.organization_id == organization_id for source in config.sources):
        raise HTTPException(
            status_code=409,
            detail="Der Organisation sind noch Drohnen zugeordnet.",
        )
    org.delete_organization(organization_id, actor=audit_name(user))
    events.record(
        "info",
        f"🏢 Organisation gelöscht: {current['name']}",
        actor=audit_name(user),
        organization_id=current["parent_id"],
    )
    return {"success": True}


# ---------------------------------------------------------
# Konten
# ---------------------------------------------------------

@router.get("/users", dependencies=[need(("users", MANAGE))])
def list_users(access: Access) -> dict:
    return {"users": [access.account_view(account) for account in access.visible_accounts()]}


@router.post("/users", dependencies=[need(("users", MANAGE))])
def create_user(
    payload: UserCreate, user: User, org: Orgs, access: Access, auth: Auth,
    mails: AccountMails, events: EventLog,
) -> dict:
    access.require_manage("users", payload.organization_id)
    if org.role(payload.role) is None:
        raise HTTPException(status_code=422, detail="Unbekannte Rolle.")
    access.require_grantable([payload.role], payload.organization_id)
    password = payload.password
    if payload.invite:
        if not mails.available:
            raise HTTPException(status_code=409, detail="Konto-E-Mails sind nicht eingerichtet.")
        if not EMAIL_ADDRESS_PATTERN.match(payload.email.strip()):
            raise HTTPException(status_code=422, detail="Für die Einladung fehlt eine gültige E-Mail-Adresse.")
        # Unbekannter Platzhalter, bis das Konto selbst eines setzt.
        password = secrets.token_urlsafe(32)
    elif len(password) < 10:
        raise HTTPException(status_code=422, detail="Das Passwort muss mindestens 10 Zeichen haben.")
    created = auth.create_user(
        payload.username,
        password,
        payload.role,
        organization_id=payload.organization_id,
        display_name=payload.display_name,
        email=payload.email,
        actor=audit_name(user),
        first_name=payload.first_name,
        last_name=payload.last_name,
        nickname=payload.nickname,
    )
    events.record(
        "info",
        f"👤 Konto angelegt: {created['username']}",
        actor=audit_name(user),
        organization_id=payload.organization_id,
    )
    # Das Konto besteht auch bei Versandfehler; der Link lässt sich nachsenden.
    mail_error = ""
    if payload.invite:
        try:
            mails.send_link(created["user_id"], INVITE)
        except MailDeliveryError as exc:
            mail_error = str(exc)
    return {
        "success": True,
        "invited": payload.invite and not mail_error,
        "mail_error": mail_error,
        "user": access.account_view(org.user_by_id(created["user_id"])),
    }


@router.post("/users/{user_id}/password-link", dependencies=[need(("users", MANAGE))])
def send_password_link(user_id: int, user: User, org: Orgs, access: Access, mails: AccountMails) -> dict:
    """Einladung (noch nie angemeldet) bzw. Reset-Link an das Konto senden."""

    target = access.require_account(user_id)
    try:
        mails.send_link(user_id, RESET if target["last_login_at"] else INVITE)
    except MailDeliveryError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    org.audit(audit_name(user), "Passwort-Link gesendet", target["username"])
    return {"success": True}


@router.patch("/users/{user_id}", dependencies=[need(("users", MANAGE))])
def update_user(
    user_id: int, payload: UserUpdate, user: User, org: Orgs, access: Access, auth: Auth,
    mails: AccountMails,
) -> dict:
    target = access.require_account(user_id)
    changes = payload.model_dump(exclude_unset=True)
    if "platform_admin" in changes and not access.platform_admin:
        raise HTTPException(
            status_code=403,
            detail="Die Superadmin-Rolle vergibt nur ein Superadmin.",
        )
    if changes.get("active") is False and target["id"] == user.get("user_id"):
        raise HTTPException(status_code=409, detail="Das eigene Konto lässt sich nicht sperren.")
    password = changes.pop("password", None)
    if changes.get("email") is not None:
        org.ensure_email_free(changes["email"], user_id)
    if password:
        auth.set_password(user_id, password, actor=audit_name(user))
    if changes:
        org.update_user(user_id, actor=audit_name(user), **changes)
    _mail_account_changes(org, mails, target, password_changed=bool(password))
    return {"success": True, "user": access.account_view(org.user_by_id(user_id))}


@router.delete("/users/{user_id}", dependencies=[need(("users", MANAGE))])
def delete_user(user_id: int, user: User, org: Orgs, access: Access, events: EventLog) -> dict:
    target = access.require_account(user_id)
    if target["id"] == user.get("user_id"):
        raise HTTPException(status_code=409, detail="Das eigene Konto kann nicht gelöscht werden.")
    org.delete_user(user_id, actor=audit_name(user))
    events.record("info", f"👤 Konto gelöscht: {target['username']}", actor=audit_name(user))
    return {"success": True}


@router.put("/users/{user_id}/memberships/{organization_id}", dependencies=[need(("users", MANAGE))])
def set_membership(
    user_id: int, organization_id: int, payload: MembershipUpdate,
    user: User, org: Orgs, access: Access,
) -> dict:
    access.require_manage("users", organization_id)
    access.require_member_target(user_id)
    roles = payload.roles if payload.roles is not None else [payload.role or ""]
    current = {
        item["role"] for item in org.memberships(user_id)
        if item["organization_id"] == organization_id
    }
    # Vergeben wie entziehen: nur Rollen, deren Rechte man selbst hat.
    access.require_grantable(current ^ set(roles), organization_id)
    org.set_roles(user_id, organization_id, roles, actor=audit_name(user))
    return {"success": True, "user": access.account_view(org.user_by_id(user_id))}


@router.delete("/users/{user_id}/memberships/{organization_id}", dependencies=[need(("users", MANAGE))])
def remove_membership(user_id: int, organization_id: int, user: User, org: Orgs, access: Access) -> dict:
    access.require_manage("users", organization_id)
    access.require_member_target(user_id)
    access.require_grantable([
        item["role"] for item in org.memberships(user_id)
        if item["organization_id"] == organization_id
    ], organization_id)
    org.remove_membership(user_id, organization_id, actor=audit_name(user))
    return {"success": True, "user": access.account_view(org.user_by_id(user_id))}


def _mail_account_changes(
    org: OrgService, mails, before: dict, *, password_changed: bool,
) -> None:
    """Betroffene über Passwort- und Adressänderungen informieren."""

    after = org.user_by_id(before["id"])
    previous = before["email"].strip()
    if previous and previous.casefold() != after["email"].strip().casefold():
        mails.email_changed(before["id"], previous)
    if password_changed:
        mails.password_changed(before["id"])


# ---------------------------------------------------------
# Fernpilotennachweise
# ---------------------------------------------------------

@router.post("/users/{user_id}/qualifications", dependencies=[VIEWER])
def add_qualification(
    user_id: int, payload: QualificationCreate, user: User, org: Orgs, access: Access,
) -> dict:
    access.require_qualification_access(user_id)
    item = org.add_qualification(
        user_id,
        kind=payload.kind,
        reference=payload.reference,
        valid_until=payload.valid_until,
        note=payload.note,
        actor=audit_name(user),
    )
    return {"success": True, "qualification": item}


@router.delete("/qualifications/{qualification_id}", dependencies=[VIEWER])
def delete_qualification(qualification_id: int, user: User, org: Orgs, access: Access) -> dict:
    item = org.qualification(qualification_id)
    if item is None:
        raise OrgNotFoundError("Nachweis nicht gefunden.")
    access.require_qualification_access(item["user_id"])
    org.delete_qualification(qualification_id, actor=audit_name(user))
    return {"success": True}


# ---------------------------------------------------------
# Eigenes Konto
# ---------------------------------------------------------

def _own_account(org: OrgService, mails, stored: dict) -> dict:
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
        "email_needs_password": mails.available,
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
        "rights": own_rights(org, stored),
    }


def _own_stored(org: OrgService, user: dict) -> dict:
    stored = org.user_by_id(user.get("user_id") or 0)
    if stored is None:
        raise HTTPException(status_code=404, detail="Kein persönliches Konto.")
    return stored


def _verify_current_password(
    request: Request, auth, limiter, stored: dict, password: str | None,
) -> None:
    """Mit Anmeldesperre, damit sich das Passwort nicht erraten lässt."""

    client_ip = request.client.host if request.client else "unknown"
    retry_after = limiter.retry_after(stored["username"], client_ip)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Fehlversuche. Bitte später erneut versuchen.",
            headers={"Retry-After": str(retry_after)},
        )
    if not auth._verify_password(password or "", stored["password_hash"]):
        limiter.record_failure(stored["username"], client_ip)
        raise HTTPException(status_code=403, detail="Das bisherige Passwort ist falsch.")
    limiter.record_success(stored["username"], client_ip)


@router.get("/me", dependencies=[VIEWER])
def me(user: User, org: Orgs, mails: AccountMails) -> dict:
    return {"user": _own_account(org, mails, _own_stored(org, user))}


@router.patch("/me", dependencies=[VIEWER])
def update_me(
    payload: OwnAccountUpdate, request: Request, response: Response,
    user: User, org: Orgs, auth: Auth, mails: AccountMails, limiter: RateLimiter,
) -> dict:
    stored = _own_stored(org, user)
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
        org.ensure_email_free(email, stored["id"])
        if mails.available and email.casefold() != stored["email"].strip().casefold():
            _verify_current_password(request, auth, limiter, stored, payload.current_password)
        changes["email"] = email
    password_changed = False
    if payload.new_password:
        _verify_current_password(request, auth, limiter, stored, payload.current_password)
        if payload.new_password == payload.current_password:
            raise HTTPException(status_code=422, detail="Das neue Passwort muss sich vom bisherigen unterscheiden.")
        if payload.new_password.strip().lower() == stored["username"]:
            raise HTTPException(status_code=422, detail="Das Passwort darf nicht dem Benutzernamen entsprechen.")
        auth.set_password(stored["id"], payload.new_password, actor=stored["username"])
        password_changed = True
    if changes:
        org.update_user(stored["id"], actor=stored["username"], **changes)
    _mail_account_changes(org, mails, stored, password_changed=password_changed)
    if password_changed:
        # Andere Sitzungen enden mit dem alten Passwort; diese bleibt bestehen.
        session = auth._session_user(org.user_by_id(stored["id"]))
        response.set_cookie(
            auth.COOKIE_NAME,
            auth.create_token(session),
            max_age=auth.SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=secure_cookies(request),
            path="/",
        )
    return {
        "success": True,
        "password_changed": password_changed,
        "user": _own_account(org, mails, org.user_by_id(stored["id"])),
    }


@router.get("/audit", dependencies=[need(("organization", MANAGE), ("users", MANAGE))])
def audit(org: Orgs, access: Access) -> dict:
    return {"entries": org.audit_entries(access.audit_scope())}
