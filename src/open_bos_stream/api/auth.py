"""Anmeldung, Einrichtung, Passwort-Links, Medien-Freigabe, Simulation."""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from open_bos_stream.api.deps import (
    AccountMails,
    Auth,
    Config,
    OptionalUser,
    Orgs,
    RateLimiter,
    User,
)
from open_bos_stream.auth import simulation
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.middleware import secure_cookies
from open_bos_stream.auth.rate_limit import SHARED_PROXY_ADDRESSES
from open_bos_stream.auth.service import AuthError, AuthService
from open_bos_stream.auth.guest_access import (
    allowed_media_paths,
    is_guest,
    media_uri_allowed,
)
from open_bos_stream.auth.permissions import public_user
from open_bos_stream.auth.roles import GUEST, PUBLIC, SUPERADMIN


router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = logging.getLogger(__name__)


class Credentials(BaseModel):
    # Benutzername oder E-Mail-Adresse.
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class SetupRequest(Credentials):
    setup_code: str = Field(default="", max_length=32)


@router.get("/status", dependencies=[PUBLIC])
async def status(user: OptionalUser, auth: Auth):
    return {
        "configured": auth.configured,
        "user": public_user(user),
    }


@router.post("/setup", dependencies=[PUBLIC])
async def setup(payload: SetupRequest, request: Request, response: Response, auth: Auth):
    # Der Einrichtungscode steht in config/setup.code (der Installer zeigt ihn
    # an) und verhindert, dass ein Fremder einen frisch installierten Server
    # übernimmt.
    try:
        user = auth.complete_setup(
            payload.username,
            payload.password,
            payload.setup_code,
        )
    except AuthError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _set_session(request, response, auth, auth.create_token(user))
    return {"success": True, "user": public_user(user)}


@router.post("/login", dependencies=[PUBLIC])
async def login(
    payload: Credentials, request: Request, response: Response, auth: Auth, limiter: RateLimiter,
):
    client_ip = request.client.host if request.client else "unknown"
    login_name = auth.login_name(payload.username)
    retry_after = limiter.retry_after(
        login_name,
        client_ip,
    )
    if retry_after:
        logger.warning(
            "Anmeldung vorübergehend gesperrt: Benutzer %r, IP %s, "
            "Restzeit %ss",
            login_name,
            client_ip,
            retry_after,
        )
        raise HTTPException(
            status_code=429,
            detail=(
                "Zu viele fehlgeschlagene Anmeldungen. "
                "Bitte später erneut versuchen."
            ),
            headers={"Retry-After": str(retry_after)},
        )
    user = auth.authenticate(payload.username, payload.password)
    if not user:
        retry_after = limiter.record_failure(
            login_name,
            client_ip,
        )
        logger.warning(
            "Fehlgeschlagene Anmeldung: Benutzer %r, IP %s%s",
            login_name,
            client_ip,
            (
                f", für {retry_after}s gesperrt"
                if retry_after
                else ""
            ),
        )
        raise HTTPException(
            status_code=401,
            detail="Benutzername, E-Mail oder Passwort ist falsch.",
        )
    limiter.record_success(login_name, client_ip)
    _set_session(request, response, auth, auth.create_token(user))
    return {"success": True, "user": public_user(user)}


FORGOT_MESSAGE = (
    "Wenn es zu dieser Angabe ein aktives Konto mit E-Mail-Adresse gibt, "
    "ist jetzt eine Nachricht unterwegs."
)
LINK_INVALID = "Der Link ist ungültig, abgelaufen oder bereits benutzt."


class ForgotRequest(BaseModel):
    username: str = Field(min_length=1, max_length=254)


class LinkRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class NewPasswordRequest(LinkRequest):
    password: str = Field(min_length=10, max_length=1024)


@router.post("/password/forgot", dependencies=[PUBLIC])
def forgot_password(payload: ForgotRequest, request: Request, mails: AccountMails):
    """Antwortet immer gleich, damit sich keine Konten erraten lassen."""

    if not mails.available:
        raise HTTPException(status_code=409, detail="Konto-E-Mails sind nicht eingerichtet.")
    client_ip = request.client.host if request.client else "unknown"
    # Hinter einem lokalen Proxy teilen sich alle Geräte eine Adresse.
    if client_ip not in SHARED_PROXY_ADDRESSES and not mails.client_limit.allow(client_ip):
        raise HTTPException(status_code=429, detail="Zu viele Anfragen. Bitte später erneut versuchen.")
    mails.request_reset(payload.username)
    return {"success": True, "message": FORGOT_MESSAGE}


@router.post("/password/check", dependencies=[PUBLIC])
def check_password_link(payload: LinkRequest, mails: AccountMails):
    resolved = mails.links.resolve(payload.token)
    if resolved is None:
        raise HTTPException(status_code=410, detail=LINK_INVALID)
    account, purpose = resolved
    return {"username": account["username"], "purpose": purpose}


@router.post("/password/set", dependencies=[PUBLIC])
def set_password_by_link(
    payload: NewPasswordRequest, request: Request,
    auth: Auth, mails: AccountMails, limiter: RateLimiter,
):
    links = mails.links
    resolved = links.resolve(payload.token)
    if resolved is None:
        raise HTTPException(status_code=410, detail=LINK_INVALID)
    account = resolved[0]
    if payload.password.strip().lower() == account["username"]:
        raise HTTPException(status_code=422, detail="Das Passwort darf nicht dem Benutzernamen entsprechen.")
    if not links.consume(payload.token):
        raise HTTPException(status_code=410, detail=LINK_INVALID)
    auth.set_password(account["id"], payload.password, actor=account["username"])
    client_ip = request.client.host if request.client else "unknown"
    limiter.record_success(account["username"], client_ip)
    mails.password_changed(account["id"])
    return {"success": True, "username": account["username"]}


@router.get("/media-access", status_code=204, dependencies=[GUEST])
async def media_access(request: Request, user: User, config: Config):
    """Sitzungsprüfung für Caddys HLS-/WHEP-Weiterleitung.

    Gäste erhalten nur die Streams der Drohnen ihres Gastlinks. Caddy
    reicht die angefragte Adresse in X-Forwarded-Uri weiter.
    """

    allowed = allowed_media_paths(user, config)
    if allowed is not None:
        uri = request.headers.get("x-forwarded-uri", "")
        if not media_uri_allowed(uri, allowed):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Dieser Stream ist für den Gastzugang nicht freigegeben."
                    if is_guest(user)
                    else "Dieser Stream gehört zu einer anderen Organisation."
                ),
            )
    return Response(status_code=204)


@router.get("/media-token", dependencies=[GUEST])
async def media_token(user: User, auth: Auth):
    """Token für direkte WHEP-/HLS-Abrufe bei MediaMTX ohne Caddy."""

    try:
        token = auth.create_media_token(user)
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    expires_in = (
        max(0, int(user["expires_at"] - time.time()))
        if is_guest(user)
        else auth.SESSION_SECONDS
    )
    return {"token": token, "expires_in": expires_in}


@router.post("/logout", dependencies=[PUBLIC])
async def logout(request: Request, response: Response, auth: Auth):
    # Die Sitzung wird serverseitig widerrufen, nicht nur das Cookie gelöscht.
    auth.revoke_token(request.cookies.get(auth.COOKIE_NAME))
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    response.delete_cookie(simulation.COOKIE_NAME, path="/")
    return {"success": True}


class SimulationRequest(BaseModel):
    # Entweder ein Konto oder eine Rolle in einer Organisation.
    user_id: int | None = None
    role: str = Field(default="", max_length=64)
    organization_id: int | None = None


@router.get("/simulation", dependencies=[SUPERADMIN])
def simulation_targets(org: Orgs):
    """Was sich simulieren lässt."""

    return {
        "users": [
            {"id": item["id"], "username": item["username"],
             "display_name": item["display_name"] or item["username"]}
            for item in org.users()
            if item["active"] and not item["platform_admin"]
        ],
        "roles": [
            {"key": item["key"], "name": item["name"], "kind": item["organization_kind"]}
            for item in org.roles()
        ],
        "organizations": [
            {"id": item["id"], "name": item["name"], "kind": item["kind"]}
            for item in org.organizations(include_archived=False)
        ],
    }


@router.post("/simulation", dependencies=[SUPERADMIN])
def start_simulation(
    payload: SimulationRequest, request: Request, response: Response,
    admin: User, auth: Auth, org: Orgs,
):
    target = (
        {"user_id": payload.user_id}
        if payload.user_id
        else {"role": payload.role, "organization_id": payload.organization_id}
    )
    try:
        user = simulation.target_user(auth, target)
    except simulation.SimulationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    org.audit(
        audit_name(admin), "simulation.start", user["simulation"]["label"],
        payload.organization_id,
    )
    response.set_cookie(
        simulation.COOKIE_NAME,
        simulation.create_cookie(auth, admin, target),
        max_age=simulation.COOKIE_SECONDS,
        httponly=True,
        samesite="strict",
        secure=secure_cookies(request),
        path="/",
    )
    return {"success": True, "label": user["simulation"]["label"]}


@router.delete("/simulation", dependencies=[GUEST])
def stop_simulation(request: Request, response: Response, user: User, org: Orgs):
    """Ohne SUPERADMIN, weil die Anfrage selbst schon simuliert ist."""

    # Die echte Person hinter der Simulation setzt AuthMiddleware.
    admin = getattr(request.state, "real_user", None)
    if admin:
        org.audit(
            audit_name(admin), "simulation.stop",
            user["simulation"]["label"],
        )
    response.delete_cookie(simulation.COOKIE_NAME, path="/")
    return {"success": True}


def _set_session(request: Request, response: Response, auth: AuthService, token: str) -> None:
    response.delete_cookie(simulation.COOKIE_NAME, path="/")
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        samesite="strict",
        secure=secure_cookies(request),
        path="/",
    )
