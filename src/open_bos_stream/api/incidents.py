"""Einsätze: anlegen, führen, dokumentieren, Bericht.

Die Routen holen Person und Dienste über ``api/deps.py``. Rechte prüfen die
Dienste (``IncidentService``, ``IncidentMap``); die Ansichten setzt
``incidents/views.py`` zusammen. Hier bleibt, was HTTP betrifft: Eingaben,
Statuscodes, Dateien, Bericht und Paket.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api import deps
from open_bos_stream.api.deps import (
    Account, Drones, EventLog, GuestLinks, Incidents, Map, Marks, Playback, Push, Views,
)
from open_bos_stream.api.weather import default_location
from open_bos_stream.auth.guest_access import can_use_source
from open_bos_stream.auth.guest_links import MAX_HOURS, GuestLinkError
from open_bos_stream.auth.identity import audit_name, display_name
from open_bos_stream.auth.permissions import OPERATE, allowed_orgs
from open_bos_stream.auth.roles import VIEWER
from open_bos_stream.core.paths import TEMPLATES_DIR
from open_bos_stream.db.schema import INCIDENT_ROLES, INCIDENT_STATUS
from open_bos_stream.incidents.export import Entry, log_csv, map_geojson, stream_zip
from open_bos_stream.incidents.marks import finding_notice
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError, parse_time
from open_bos_stream.incidents.views import IncidentViews
from open_bos_stream.recording.playback import PlaybackPreparationError
from open_bos_stream.notifications.monitor import Notice
from open_bos_stream.version import VERSION

router = APIRouter(
    dependencies=[VIEWER],
    prefix="/api/incidents",
    tags=["Einsätze"],
)
logger = logging.getLogger(__name__)
templates = Jinja2Templates(directory=TEMPLATES_DIR)


async def _call(function, *args, **kwargs):
    """Dienstaufruf im Thread; Fehler als passende HTTP-Antwort."""

    try:
        return await run_in_threadpool(lambda: function(*args, **kwargs))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
    except IncidentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (IncidentError, GuestLinkError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ----------------------------------------------------------------------
# Wetter und Benachrichtigung
# ----------------------------------------------------------------------


def capture_weather(incident: dict, actor: str = "System") -> bool:
    """Wetter am Einsatzort ins Einsatztagebuch; läuft auch im Hintergrund."""

    settings = deps.runtime_config().weather
    if not settings.enabled:
        return False
    if incident.get("latitude") is not None and incident.get("longitude") is not None:
        location = {
            "latitude": incident["latitude"],
            "longitude": incident["longitude"],
            "name": incident.get("address") or "Einsatzort",
        }
    else:
        location = default_location(settings)
    try:
        report = deps.weather_service().report(settings, location["latitude"], location["longitude"])
    except Exception:  # Wetter darf das Anlegen nie verhindern.
        logger.exception("Wetter für Einsatz %s nicht erfasst.", incident["id"])
        return False
    snapshot = {
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "location": location,
        "current": report.get("current"),
        "derived": report.get("derived"),
        "assessment": report.get("assessment"),
        "alerts": [
            {"event": item.get("event"), "headline": item.get("headline")}
            for item in report.get("alerts") or []
        ],
        "kp": report.get("kp"),
        "sun": report.get("sun"),
        "attribution": report.get("attribution"),
    }
    deps.incident_service().set_weather(incident["id"], snapshot, actor)
    return True


def _announce(incident: dict, user: dict, events, push) -> None:
    title = incident["keyword"] or incident["title"] or "Einsatz"
    place = f" · {incident['address']}" if incident["address"] else ""
    kind = "Übung" if incident.get("exercise") else "Einsatz"
    events.record(
        "info" if incident.get("exercise") else "warning",
        f"🚨 {kind} {incident['code']} angelegt: {title}{place}",
        actor=audit_name(user),
        organization_id=incident["lead_organization_id"],
    )
    push.enqueue(
        Notice(
            event="incident_started",
            subject=f"{kind}: {title}",
            body=(incident["address"] or "Neuer Drohneneinsatz") + f" ({incident['code']})",
            incident_id=incident["id"],
            url=f"/#incidents/{incident['id']}",
        )
    )


# ----------------------------------------------------------------------
# Eingaben
# ----------------------------------------------------------------------


class IncidentCreate(BaseModel):
    lead_organization_id: int
    alarm_at: str | None = Field(default=None, max_length=40)
    keyword: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=120)
    address: str = Field(default="", max_length=200)
    latitude: float | None = None
    longitude: float | None = None
    alarm_text: str = Field(default="", max_length=4000)
    alerted_units: str = Field(default="", max_length=300)
    dispatch_number: str = Field(default="", max_length=40)
    exercise: bool = False
    source_ids: list[str] = Field(default_factory=list, max_length=200)

class IncidentUpdate(BaseModel):
    alarm_at: str | None = Field(default=None, max_length=40)
    keyword: str | None = Field(default=None, max_length=80)
    title: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=200)
    alarm_text: str | None = Field(default=None, max_length=4000)
    alerted_units: str | None = Field(default=None, max_length=300)
    dispatch_number: str | None = Field(default=None, max_length=40)
    summary: str | None = Field(default=None, max_length=8000)
    lead_organization_id: int | None = None
    exercise: bool | None = None

class PositionUpdate(BaseModel):
    latitude: float | None = None
    longitude: float | None = None

class StatusUpdate(BaseModel):
    status: str = Field(max_length=16)
    ended_at: str | None = Field(default=None, max_length=40)

class OrganizationIn(BaseModel):
    organization_id: int

class ParticipantIn(BaseModel):
    role: str = Field(max_length=40)
    user_id: int | None = None
    name: str = Field(default="", max_length=80)
    organization_id: int | None = None
    from_at: str | None = Field(default=None, max_length=40)
    until_at: str | None = Field(default=None, max_length=40)
    note: str = Field(default="", max_length=200)

class ParticipantUpdate(BaseModel):
    role: str | None = Field(default=None, max_length=40)
    from_at: str | None = Field(default=None, max_length=40)
    until_at: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=200)

class SourceIn(BaseModel):
    source_id: str = Field(max_length=64)

class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)

class MapItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    geometry: dict
    status: str = Field(default="open", max_length=16)
    assignee: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=300)

class MapItemUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    geometry: dict | None = None
    status: str | None = Field(default=None, max_length=16)
    assignee: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=300)

class MarkIn(BaseModel):
    kind: str = Field(max_length=16)
    latitude: float
    longitude: float
    label: str = Field(default="", max_length=60)
    note: str = Field(default="", max_length=300)
    symbol: str = Field(default="", max_length=40)
    # "web" (auf der Karte gesetzt) oder "live" (aus dem Livebild).
    origin: str = Field(default="web", pattern="^(web|live)$")
    snapshot: str | None = Field(default=None, max_length=200)

class MarkUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=300)
    latitude: float | None = None
    longitude: float | None = None

class PilotPointIn(BaseModel):
    kind: str = Field(default="finding", pattern="^(finding|sign)$")
    symbol: str = Field(default="", max_length=40)

class GridIn(BaseModel):
    west: float
    south: float
    east: float
    north: float
    rows: int = Field(ge=1, le=12)
    columns: int = Field(ge=1, le=12)
    prefix: str = Field(default="", max_length=10)

class IncidentGuestLinkIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    hours: float = Field(gt=0, le=MAX_HOURS)


# ----------------------------------------------------------------------
# Übersicht und Anlegen
# ----------------------------------------------------------------------


@router.get("")
async def list_incidents(user: Account, incidents: Incidents, views: Views) -> dict:
    items = await run_in_threadpool(incidents.visible, user)
    lead_ids = allowed_orgs(user, "incidents", OPERATE)
    organizations = await run_in_threadpool(incidents.all_organizations)
    return {
        "incidents": [views.summary(item) for item in items],
        "lead_options": [
            item for item in organizations
            if lead_ids is None or item["id"] in lead_ids
        ],
        "roles": INCIDENT_ROLES,
        "statuses": INCIDENT_STATUS,
        "sources": [{"id": item.id, "name": item.name} for item in views.usable_sources(user)],
    }


@router.post("")
async def create_incident(
    payload: IncidentCreate, background: BackgroundTasks,
    user: Account, incidents: Incidents, views: Views, events: EventLog, push: Push,
) -> dict:
    data = payload.model_dump(exclude={"source_ids"})
    incident = await _call(incidents.create, user, **data)
    for source_id in payload.source_ids:
        source = views.source(source_id)
        if source is not None and source.enabled and can_use_source(user, source, "drones", OPERATE):
            incident = await _call(incidents.add_source, user, incident["id"], source)
    background.add_task(capture_weather, incident, "System")
    await run_in_threadpool(_announce, incident, user, events, push)
    return {"success": True, "incident": views.summary(incident)}


@router.get("/{incident_id}")
async def get_incident(incident_id: int, user: Account, views: Views) -> dict:
    return await _call(views.detail, user, incident_id)


@router.patch("/{incident_id}")
async def update_incident(
    incident_id: int, payload: IncidentUpdate, user: Account, incidents: Incidents, views: Views,
) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    await _call(incidents.update, user, incident_id, **changes)
    return await _call(views.detail, user, incident_id)


@router.post("/{incident_id}/status")
async def change_status(
    incident_id: int, payload: StatusUpdate,
    user: Account, incidents: Incidents, views: Views, links: GuestLinks, events: EventLog,
) -> dict:
    incident = await _call(incidents.set_status, user, incident_id, payload.status, ended_at=payload.ended_at)
    if incident["status"] != "running":
        revoked = await run_in_threadpool(links.revoke_for_incident, incident_id, "Einsatzende")
        if revoked:
            await run_in_threadpool(
                incidents.record, incident_id,
                f"{revoked} Gastlink(s) mit dem Einsatzende gesperrt", kind="guest",
            )
        await run_in_threadpool(deps.pilot_map().end_incident, incident_id)
    if payload.status == "ended":
        events.record(
            "info",
            f"🚨 Einsatz {incident['code']} beendet",
            actor=audit_name(user),
            organization_id=incident["lead_organization_id"],
        )
    return await _call(views.detail, user, incident_id)


@router.delete("/{incident_id}")
async def delete_incident(
    incident_id: int, user: Account, incidents: Incidents, links: GuestLinks, events: EventLog,
) -> dict:
    incident = await _call(incidents.delete, user, incident_id)
    await run_in_threadpool(links.revoke_for_incident, incident_id, audit_name(user))
    events.record(
        "warning",
        f"🚨 Einsatz {incident['code']} gelöscht",
        actor=audit_name(user),
        organization_id=incident["lead_organization_id"],
    )
    return {"success": True}


# ----------------------------------------------------------------------
# Wehren, Personen, Drohnen, Verlauf
# ----------------------------------------------------------------------


@router.post("/{incident_id}/organizations")
async def add_organization(
    incident_id: int, payload: OrganizationIn, user: Account, incidents: Incidents, views: Views,
) -> dict:
    await _call(incidents.add_organization, user, incident_id, payload.organization_id)
    return await _call(views.detail, user, incident_id)


@router.delete("/{incident_id}/organizations/{organization_id}")
async def remove_organization(
    incident_id: int, organization_id: int, user: Account, incidents: Incidents, views: Views,
) -> dict:
    await _call(incidents.remove_organization, user, incident_id, organization_id)
    return await _call(views.detail, user, incident_id)


@router.post("/{incident_id}/participants")
async def add_participant(
    incident_id: int, payload: ParticipantIn, user: Account, incidents: Incidents, views: Views,
) -> dict:
    await _call(incidents.add_participant, user, incident_id, **payload.model_dump())
    return await _call(views.detail, user, incident_id)


@router.patch("/{incident_id}/participants/{participant_id}")
async def update_participant(
    incident_id: int, participant_id: int, payload: ParticipantUpdate,
    user: Account, incidents: Incidents, views: Views,
) -> dict:
    await _call(
        incidents.update_participant, user, incident_id, participant_id,
        **payload.model_dump(exclude_unset=True),
    )
    return await _call(views.detail, user, incident_id)


@router.delete("/{incident_id}/participants/{participant_id}")
async def remove_participant(
    incident_id: int, participant_id: int, user: Account, incidents: Incidents, views: Views,
) -> dict:
    await _call(incidents.remove_participant, user, incident_id, participant_id)
    return await _call(views.detail, user, incident_id)


@router.post("/{incident_id}/sources")
async def add_source(
    incident_id: int, payload: SourceIn, user: Account, incidents: Incidents, views: Views,
) -> dict:
    source = views.source(payload.source_id)
    if source is None or not source.enabled:
        raise HTTPException(status_code=422, detail="Unbekannte oder deaktivierte Drohne.")
    if not can_use_source(user, source, "drones", OPERATE):
        raise HTTPException(
            status_code=403,
            detail="Drohnen einer anderen Wehr ordnet deren Drohnenteam zu.",
        )
    await _call(incidents.add_source, user, incident_id, source)
    return await _call(views.detail, user, incident_id)


@router.delete("/{incident_id}/sources/{source_id}")
async def remove_source(
    incident_id: int, source_id: str, user: Account, incidents: Incidents, views: Views,
) -> dict:
    source = views.source(source_id)
    await _call(
        incidents.remove_source, user, incident_id, source_id,
        organization_id=source.organization_id if source else None,
    )
    return await _call(views.detail, user, incident_id)


@router.post("/{incident_id}/notes")
async def add_note(
    incident_id: int, payload: NoteIn, user: Account, incidents: Incidents, views: Views,
) -> dict:
    await _call(incidents.add_note, user, incident_id, payload.text)
    return await _call(views.detail, user, incident_id)


@router.post("/{incident_id}/weather")
async def refresh_weather(incident_id: int, user: Account, incidents: Incidents, views: Views) -> dict:
    incident = await _call(incidents.require, user, incident_id, edit=True)
    captured = await run_in_threadpool(capture_weather, incident, display_name(user))
    if not captured:
        raise HTTPException(
            status_code=503,
            detail="Wetter konnte nicht erfasst werden (Wettermodul aus oder nicht erreichbar).",
        )
    return await _call(views.detail, user, incident_id)


@router.get("/{incident_id}/media/{name}")
async def incident_media(
    incident_id: int, name: str, user: Account, incidents: Incidents, views: Views,
    playback: Playback, download: bool = False, play: bool = False,
):
    incident = await _call(incidents.require, user, incident_id)
    items = await run_in_threadpool(views.media, incident)
    item = next((entry for entry in items if entry["name"] == name), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Aufnahme gehört nicht zu diesem Einsatz.")
    file = views.media_file(item)
    if file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden.")
    if play and item["type"] != "snapshot":
        # Wiedergabe im Browser: abgeschlossene, kompatible Kopie (H.264, faststart).
        try:
            file = await run_in_threadpool(playback.prepare, file)
        except PlaybackPreparationError as exc:
            logger.warning("Aufnahme %s nicht aufbereitet: %s", file.name, exc)
            raise HTTPException(
                status_code=422,
                detail="Das Video konnte für den Browser nicht aufbereitet werden. Bitte herunterladen.",
            ) from exc
    return FileResponse(
        path=file,
        filename=file.name if download else None,
        media_type="image/jpeg" if item["type"] == "snapshot" else "video/mp4",
    )


# ----------------------------------------------------------------------
# Einsatzkarte (Quadranten)
# ----------------------------------------------------------------------


async def _map_response(user: dict, incident_id: int, incidents, incident_map) -> dict:
    incident = await _call(incidents.require, user, incident_id)
    state = await run_in_threadpool(incident_map.snapshot, incident, None)
    state.update(incident_map.rights(user, incident))
    return state


@router.get("/{incident_id}/map")
async def get_map(
    incident_id: int, user: Account, incidents: Incidents, incident_map: Map,
    since: int | None = None,
) -> dict:
    incident = await _call(incidents.require, user, incident_id)
    state = await run_in_threadpool(incident_map.snapshot, incident, since)
    state.update(incident_map.rights(user, incident))
    return state


@router.post("/{incident_id}/map/items")
async def add_map_item(
    incident_id: int, payload: MapItemIn, user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    await _call(incident_map.add_item, user, incident_id, **payload.model_dump())
    return await _map_response(user, incident_id, incidents, incident_map)


@router.post("/{incident_id}/map/grid")
async def add_map_grid(
    incident_id: int, payload: GridIn, user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    await _call(incident_map.add_grid, user, incident_id, **payload.model_dump())
    return await _map_response(user, incident_id, incidents, incident_map)


@router.post("/{incident_id}/map/items/from-pilot/{element_id}")
async def take_over_pilot_area(
    incident_id: int, element_id: str, user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    """In Pilot 2 gezeichnete Fläche als Quadrant übernehmen."""

    await _call(deps.pilot_map().take_over, user, element_id, incident_id, incident_map)
    return await _map_response(user, incident_id, incidents, incident_map)


@router.post("/{incident_id}/map/marks")
async def add_map_mark(
    incident_id: int, payload: MarkIn, user: Account, incidents: Incidents, incident_map: Map,
    marks: Marks, push: Push,
) -> dict:
    """Fund oder taktisches Zeichen setzen; Funde melden sich per Push."""

    mark = await _call(marks.add, user, incident_id, **payload.model_dump())
    if mark["kind"] == "finding":
        incident = await _call(incidents.require, user, incident_id)
        push.enqueue(finding_notice(incident, mark))
    return await _map_response(user, incident_id, incidents, incident_map)


@router.patch("/{incident_id}/map/marks/{mark_id}")
async def update_map_mark(
    incident_id: int, mark_id: int, payload: MarkUpdate,
    user: Account, incidents: Incidents, incident_map: Map, marks: Marks,
) -> dict:
    await _call(marks.update, user, incident_id, mark_id, **payload.model_dump(exclude_unset=True))
    return await _map_response(user, incident_id, incidents, incident_map)


@router.delete("/{incident_id}/map/marks/{mark_id}")
async def delete_map_mark(
    incident_id: int, mark_id: int, user: Account, incidents: Incidents, incident_map: Map, marks: Marks,
) -> dict:
    await _call(marks.delete, user, incident_id, mark_id)
    return await _map_response(user, incident_id, incidents, incident_map)


@router.post("/{incident_id}/map/marks/from-pilot/{element_id}")
async def take_over_pilot_point(
    incident_id: int, element_id: str, payload: PilotPointIn,
    user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    """In Pilot 2 gesetzten Punkt als Fund oder Zeichen übernehmen."""

    await _call(deps.pilot_map().take_over_point, user, element_id, incident_id,
                kind=payload.kind, symbol=payload.symbol)
    return await _map_response(user, incident_id, incidents, incident_map)


@router.get("/{incident_id}/map/coverage")
async def map_coverage(
    incident_id: int, user: Account, incidents: Incidents, incident_map: Map, drones: Drones,
) -> dict:
    """Überflogene Fläche (Schätzung) und Anteil je Quadrant."""

    incident = await _call(incidents.require, user, incident_id)
    return await run_in_threadpool(drones.coverage, incident, incident_map.items(incident_id))


@router.patch("/{incident_id}/map/items/{item_id}")
async def update_map_item(
    incident_id: int, item_id: int, payload: MapItemUpdate,
    user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    await _call(incident_map.update_item, user, incident_id, item_id, **payload.model_dump(exclude_unset=True))
    return await _map_response(user, incident_id, incidents, incident_map)


@router.delete("/{incident_id}/map/items/{item_id}")
async def delete_map_item(
    incident_id: int, item_id: int, user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    await _call(incident_map.delete_item, user, incident_id, item_id)
    return await _map_response(user, incident_id, incidents, incident_map)


@router.put("/{incident_id}/map/position")
async def set_map_position(
    incident_id: int, payload: PositionUpdate, user: Account, incidents: Incidents, incident_map: Map,
) -> dict:
    await _call(incident_map.require_editable, user, incident_id)
    await _call(
        incidents.update, user, incident_id,
        latitude=payload.latitude, longitude=payload.longitude,
    )
    return await _map_response(user, incident_id, incidents, incident_map)


# ----------------------------------------------------------------------
# Einsatz-Gastlinks
# ----------------------------------------------------------------------


@router.post("/{incident_id}/guest-links")
async def create_incident_link(
    incident_id: int, payload: IncidentGuestLinkIn, request: Request,
    user: Account, incidents: Incidents, links: GuestLinks, events: EventLog,
) -> dict:
    incident = await _call(incidents.require, user, incident_id, edit=True)
    await _call(incidents.require_guest_links, user, incident)
    if incident["status"] != "running":
        raise HTTPException(status_code=422, detail="Gastlinks gibt es nur für laufende Einsätze.")
    link, token = await _call(
        links.create,
        label=payload.label,
        source_ids=[],
        hours=payload.hours,
        created_by=audit_name(user),
        organization_id=incident["lead_organization_id"],
        incident_id=incident_id,
    )
    until = time.strftime("%d.%m. %H:%M", time.localtime(link.expires_at))
    await run_in_threadpool(
        incidents.record, incident_id,
        f"Gastlink „{link.label}“ erstellt (gültig bis {until} Uhr, spätestens bis Einsatzende)",
        actor=display_name(user), kind="guest",
    )
    events.record(
        "info",
        f"🔗 Einsatz-Gastlink „{link.label}“ für {incident['code']} von {audit_name(user)} erstellt",
        organization_id=incident["lead_organization_id"],
    )
    return {
        "success": True,
        "url": str(request.base_url).rstrip("/") + f"/g/{token}",
        "link": link.public(),
    }


@router.delete("/{incident_id}/guest-links/{link_id}")
async def revoke_incident_link(
    incident_id: int, link_id: str, user: Account, incidents: Incidents, links: GuestLinks,
) -> dict:
    incident = await _call(incidents.require, user, incident_id, edit=True)
    await _call(incidents.require_guest_links, user, incident)
    link = next(
        (item for item in links.list() if item.id == link_id and item.incident_id == incident_id),
        None,
    )
    if link is None:
        raise HTTPException(status_code=404, detail="Gastlink nicht gefunden.")
    link = await run_in_threadpool(links.revoke, link_id, audit_name(user))
    await run_in_threadpool(
        incidents.record, incident_id, f"Gastlink „{link.label}“ gesperrt",
        actor=display_name(user), kind="guest",
    )
    return {"success": True, "link": link.public()}


# ----------------------------------------------------------------------
# Bericht
# ----------------------------------------------------------------------


def _local(value: str | None, with_date: bool = True) -> str:
    if not value:
        return "–"
    try:
        moment = parse_time(value)
    except IncidentError:
        return value
    return moment.strftime("%d.%m.%Y %H:%M" if with_date else "%H:%M")


def _report_context(user: dict, detail: dict, media_url) -> dict:
    """``media_url(item)``: Adresse eines Snapshots im Bericht, None ohne Bilder."""

    return {
        "version": VERSION,
        "detail": detail,
        "incident": detail["incident"],
        "local": _local,
        "media_url": media_url,
        "printed_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "printed_by": display_name(user),
    }


@router.get("/{incident_id}/report", response_class=HTMLResponse)
async def incident_report(incident_id: int, request: Request, user: Account, views: Views):
    detail = await _call(views.detail, user, incident_id)
    return templates.TemplateResponse(
        request=request,
        name="incident_report.html",
        context=_report_context(
            user, detail,
            lambda item: f"/api/incidents/{incident_id}/media/{quote(item['name'])}",
        ),
    )


# ----------------------------------------------------------------------
# Einsatzpaket für die Ablage
# ----------------------------------------------------------------------


@router.get("/{incident_id}/export")
async def export_overview(incident_id: int, user: Account, views: Views) -> dict:
    """Was im Paket läge, mit Größen."""

    return await _call(views.export_overview, user, incident_id)


def _export_package(views: IncidentViews, incident_map, user: dict, incident_id: int,
                    videos: bool, snapshots: bool, telemetry: bool) -> tuple[str, list[Entry]]:
    incident = views.incidents.require_exportable(user, incident_id)
    files = views.export_files(incident)
    chosen = (files["videos"] if videos else []) + (files["snapshots"] if snapshots else [])
    telemetry = telemetry and bool(views.drones.summary(incident_id))
    parts = ["Bericht", "Verlauf", "Karte"]
    if videos:
        parts.append(f"{len(files['videos'])} Videos")
    if snapshots:
        parts.append(f"{len(files['snapshots'])} Snapshots")
    if telemetry:
        parts.append("Drohnendaten")
    # Vor dem Zusammenstellen, damit der Eintrag selbst im Paket steht.
    views.incidents.record(
        incident_id, "Einsatzpaket heruntergeladen: " + ", ".join(parts),
        actor=display_name(user), kind="export",
    )
    detail = views.detail(user, incident_id)
    report = templates.get_template("incident_report.html").render(_report_context(
        user, detail,
        (lambda item: f"snapshots/{quote(item['name'])}") if snapshots else None,
    ))
    entries = [
        Entry("bericht.html", text=[report]),
        Entry("verlauf.csv", text=[log_csv(detail["log"])]),
        Entry("karte.geojson", text=[map_geojson(incident, incident_map.items(incident_id), detail["marks"])]),
    ]
    entries += [
        Entry(f"{'snapshots' if item['type'] == 'snapshot' else 'aufnahmen'}/{item['name']}", path=path)
        for item, path in chosen
    ]
    if telemetry:
        entries += [
            Entry("drohnendaten/flugwerte.csv", text=views.drones.export_csv(incident_id)),
            Entry("drohnendaten/alle-daten.jsonl", text=views.drones.export_jsonl(incident_id)),
        ]
    prefix = "uebung" if incident.get("exercise") else "einsatz"
    return f"{prefix}_{incident['code']}", entries


@router.get("/{incident_id}/export.zip")
async def export_package(
    incident_id: int, user: Account, views: Views, incident_map: Map,
    videos: bool = True, snapshots: bool = True, telemetry: bool = True,
):
    folder, entries = await _call(
        _export_package, views, incident_map, user, incident_id, videos, snapshots, telemetry)
    return StreamingResponse(
        stream_zip(folder, entries),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{folder}.zip"',
            "Cache-Control": "no-store",
        },
    )
