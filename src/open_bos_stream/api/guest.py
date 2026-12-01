"""Gastlinks: erstellen, verwalten und als Gast ansehen."""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import (
    Auth,
    Config,
    Dashboard,
    Dji,
    EventLog,
    GuestLinks,
    Incidents,
    Map,
    OptionalUser,
    User,
)
from open_bos_stream.auth.guest_access import (
    can_use_source,
    guest_sources,
    is_guest,
)
from open_bos_stream.auth.guest_links import MAX_HOURS, GuestLinkError
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.middleware import secure_cookies
from open_bos_stream.auth.permissions import OPERATE, has_server, may
from open_bos_stream.auth.roles import GUEST, PUBLIC, need
from open_bos_stream.core.paths import TEMPLATES_DIR
from open_bos_stream.version import VERSION

router = APIRouter(tags=["Gastzugang"])
logger = logging.getLogger(__name__)

templates = Jinja2Templates(directory=TEMPLATES_DIR)

# Felder, die die Gastansicht für die Videokacheln braucht. Technische
# Angaben wie Empfangsadressen oder Laufzeitdaten bleiben intern.
GUEST_SOURCE_FIELDS = (
    "id",
    "name",
    "drone_type",
    "type",
    "profile",
    "preview_active",
    "viewer_path",
    "fullscreen_viewer_path",
    "ready",
    "online",
    "viewers",
    "codec",
    "width",
    "height",
    "health",
)


class GuestLinkCreate(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    source_ids: list[str] = Field(min_length=1, max_length=200)
    hours: float = Field(gt=0, le=MAX_HOURS)


def _link_url(request: Request, token: str) -> str:
    return str(request.base_url).rstrip("/") + f"/g/{token}"


def _source_names(config) -> dict[str, str]:
    return {source.id: source.name for source in config.sources}


def _until(link) -> str:
    return time.strftime("%d.%m. %H:%M", time.localtime(link.expires_at))


def _describe(link, config) -> dict:
    data = link.public()
    names = _source_names(config)
    data["sources"] = [
        {"id": source_id, "name": names.get(source_id, source_id)}
        for source_id in link.source_ids
    ]
    return data


# ----------------------------------------------------------------------
# Verwaltung (Admins und Superadmins)
# ----------------------------------------------------------------------


def _may_manage(user: dict, link) -> bool:
    """Wer Gastlinks in der Wehr des Links anlegen darf, verwaltet sie auch."""

    if link.organization_id is None:
        return has_server(user) or link.created_by == user.get("username")
    return has_server(user) or may(user, "guestlinks", OPERATE, link.organization_id)


@router.get("/guest-links", dependencies=[need(("guestlinks", OPERATE))])
async def list_guest_links(user: User, links: GuestLinks, config: Config) -> dict:
    items = await run_in_threadpool(links.list)
    return {
        # Einsatz-Gastlinks verwaltet der Einsatz selbst.
        "links": [
            _describe(link, config)
            for link in items
            if link.incident_id is None and _may_manage(user, link)
        ],
        "max_hours": MAX_HOURS,
    }


@router.post("/guest-links", dependencies=[need(("guestlinks", OPERATE))])
async def create_guest_link(
    payload: GuestLinkCreate, request: Request,
    user: User, links: GuestLinks, config: Config, events: EventLog,
) -> dict:
    enabled = {source.id: source for source in config.sources if source.enabled}
    unknown = [item for item in payload.source_ids if item not in enabled]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail="Unbekannte oder deaktivierte Drohne ausgewählt.",
        )
    chosen = [enabled[item] for item in payload.source_ids]
    if not all(can_use_source(user, source, "guestlinks", OPERATE) for source in chosen):
        raise HTTPException(
            status_code=403,
            detail="Gastlinks nur für Drohnen der eigenen Organisation.",
        )
    organization_id = next(
        (source.organization_id for source in chosen if source.organization_id),
        None,
    )
    creator = audit_name(user)
    try:
        link, token = await run_in_threadpool(
            lambda: links.create(
                label=payload.label,
                source_ids=payload.source_ids,
                hours=payload.hours,
                created_by=creator,
                organization_id=organization_id,
            )
        )
    except GuestLinkError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    logger.info(
        "Gastlink „%s“ von %s erstellt (Drohnen: %s, gültig bis %s).",
        link.label,
        creator,
        ", ".join(link.source_ids),
        time.strftime("%d.%m.%Y %H:%M", time.localtime(link.expires_at)),
    )
    names = _source_names(config)
    events.record(
        "info",
        f"🔗 Gastlink „{link.label}“ von {creator} erstellt · "
        + ", ".join(names.get(item, item) for item in link.source_ids)
        + f" · gültig bis {_until(link)} Uhr",
        organization_id=link.organization_id,
    )
    return {
        "success": True,
        # Der Link wird nur einmal ausgeliefert; gespeichert ist nur der Hash.
        "url": _link_url(request, token),
        "link": _describe(link, config),
    }


@router.delete("/guest-links/{link_id}", dependencies=[need(("guestlinks", OPERATE))])
async def revoke_guest_link(
    link_id: str, user: User, links: GuestLinks, config: Config, events: EventLog,
) -> dict:
    existing = next(
        (link for link in links.list() if link.id == link_id),
        None,
    )
    if existing is not None and not _may_manage(user, existing):
        raise HTTPException(403, "Dieser Gastlink gehört zu einer anderen Organisation.")
    actor = audit_name(user)
    try:
        link = await run_in_threadpool(links.revoke, link_id, actor)
    except KeyError as exc:
        raise HTTPException(404, "Gastlink wurde nicht gefunden.") from exc
    logger.info("Gastlink „%s“ von %s gesperrt.", link.label, actor)
    events.record(
        "warning",
        f"🔗 Gastlink „{link.label}“ von {actor} gesperrt",
        organization_id=link.organization_id,
    )
    return {"success": True, "link": _describe(link, config)}


# ----------------------------------------------------------------------
# Gastzugang
# ----------------------------------------------------------------------


@router.get("/g/{token}", response_class=HTMLResponse, dependencies=[PUBLIC])
async def open_guest_link(
    token: str, request: Request, current: OptionalUser,
    links: GuestLinks, incidents: Incidents, events: EventLog, auth: Auth,
):
    link = await run_in_threadpool(links.find_by_token, token)
    incident = None
    if link is not None and link.incident_id is not None:
        incident = await run_in_threadpool(incidents.get, link.incident_id)
        if incident is None or incident["status"] != "running":
            link = None
    if link is None:
        return templates.TemplateResponse(
            request=request,
            name="guest_invalid.html",
            context={"version": VERSION, "signed_in": None},
            status_code=410,
        )
    if current and not is_guest(current):
        # Eine bestehende Anmeldung nicht durch die Gastsitzung ersetzen.
        return templates.TemplateResponse(
            request=request,
            name="guest_invalid.html",
            context={"version": VERSION, "signed_in": current["username"]},
            status_code=409,
        )
    logger.info("Gastlink „%s“ geöffnet.", link.label)
    events.record(
        "success",
        f"🔗 Gastlink „{link.label}“ geöffnet",
        organization_id=link.organization_id,
    )
    if incident is not None:
        await run_in_threadpool(
            incidents.record,
            incident["id"],
            f"Gastlink „{link.label}“ geöffnet",
            kind="guest",
        )
    await run_in_threadpool(links.touch, link.id)
    response = RedirectResponse("/guest", status_code=303)
    response.set_cookie(
        auth.COOKIE_NAME,
        auth.create_guest_token(link),
        max_age=max(1, int(link.expires_at - time.time())),
        httponly=True,
        # "lax", damit der Link auch aus Messenger oder E-Mail heraus
        # funktioniert (seitenübergreifender Aufruf mit Weiterleitung).
        samesite="lax",
        secure=secure_cookies(request),
        path="/",
    )
    return response


@router.get("/guest", response_class=HTMLResponse, dependencies=[GUEST])
async def guest_page(request: Request, user: User, auth: Auth):
    if not is_guest(user):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="guest.html",
        context={
            "version": VERSION,
            "user": user,
            "media_token": auth.create_media_token(user),
            "expires_at": int(user["expires_at"]),
        },
    )


@router.get("/guest/status", dependencies=[GUEST])
async def guest_status(
    user: User, links: GuestLinks, dashboard: Dashboard, config: Config, incidents: Incidents,
) -> dict:
    if not is_guest(user):
        raise HTTPException(403, "Nur für Gastzugänge.")
    await run_in_threadpool(links.touch, user["guest_link"])
    status = await run_in_threadpool(dashboard.status)
    allowed = {source.id for source in guest_sources(user, config)}
    sources = [
        {
            key: item.get(key)
            for key in GUEST_SOURCE_FIELDS
        } | {"publish_url": ""}
        for item in status.get("sources", [])
        if item.get("id") in allowed
    ]
    result = {
        "label": user["username"].removeprefix("Gast: "),
        "expires_at": int(user["expires_at"]),
        "sources": sources,
        "incident": None,
    }
    if user.get("incident_id"):
        incident = await run_in_threadpool(incidents.get, user["incident_id"])
        if incident:
            # Nur, was die externe Stelle zur Einordnung braucht.
            result["incident"] = {
                key: incident.get(key)
                for key in ("code", "keyword", "address", "alarm_at", "latitude", "longitude", "exercise")
            }
    return result


async def _guest_incident(user: dict, incidents) -> dict:
    if not is_guest(user) or not user.get("incident_id"):
        raise HTTPException(404, "Kein Einsatz zu diesem Gastzugang.")
    incident = await run_in_threadpool(incidents.get, user["incident_id"])
    if incident is None:
        raise HTTPException(404, "Einsatz nicht gefunden.")
    return incident


@router.get("/guest/incident-map", dependencies=[GUEST])
async def guest_incident_map(
    user: User, incidents: Incidents, incident_map: Map, since: int | None = None,
) -> dict:
    """Einsatzkarte für Einsatz-Gastlinks (nur lesen)."""

    incident = await _guest_incident(user, incidents)
    state = await run_in_threadpool(incident_map.snapshot, incident, since)
    state["can_edit"] = False
    return state


@router.get("/guest/incident-positions", dependencies=[GUEST])
async def guest_incident_positions(
    user: User, incidents: Incidents, dji: Dji, after: int = 0,
) -> dict:
    """Drohnen für Einsatz-Gastlinks; Standorte von Personen bleiben intern."""

    incident = await _guest_incident(user, incidents)
    state = await run_in_threadpool(lambda: dji.drones().positions(incident, after=max(0, after)))
    state["persons"] = []
    state["streams"] = await run_in_threadpool(dji.incident_streams, incident)
    for drone in state["drones"]:
        drone["controller"] = None
    return state
