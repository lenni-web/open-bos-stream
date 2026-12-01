"""Einsätze: anlegen, führen, dokumentieren, Bericht."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.auth.identity import audit_name, display_name
from open_bos_stream.api.deps import current_account, incident_service
from open_bos_stream.core.paths import TEMPLATES_DIR
from open_bos_stream.api.dji import drone_service
from open_bos_stream.api.weather import default_location, weather_service
from open_bos_stream.auth.guest_access import can_use_source
from open_bos_stream.auth.permissions import OPERATE, VIEW, allowed_orgs, may_any
from open_bos_stream.auth.guest_links import MAX_HOURS, GuestLinkError
from open_bos_stream.auth.roles import VIEWER
from open_bos_stream.core.container import (
    config,
    guest_link_store,
    media_library,
    push_service,
    recording_library,
    server_event_log,
    snapshot_library,
)
from open_bos_stream.db.schema import INCIDENT_ROLES, INCIDENT_STATUS
from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.incidents.export import Entry, log_csv, map_geojson, stream_zip
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
    parse_time,
)
from open_bos_stream.notifications.monitor import Notice
from open_bos_stream.version import VERSION

router = APIRouter(
    dependencies=[VIEWER],
    prefix="/api/incidents",
    tags=["Einsätze"],
)
logger = logging.getLogger(__name__)
templates = Jinja2Templates(directory=TEMPLATES_DIR)


def _map() -> IncidentMap:
    return IncidentMap(incident_service())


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


def _source(source_id: str):
    return next((item for item in config.sources if item.id == source_id), None)


def _summary(incident: dict) -> dict:
    service = incident_service()
    return {
        key: incident[key]
        for key in (
            "id", "code", "title", "keyword", "address", "alarm_at", "ended_at",
            "status", "status_label", "lead_organization_id", "organization_ids",
            "latitude", "longitude", "exercise",
        )
    } | {
        "lead_name": service._org_name(incident["lead_organization_id"]),
        "source_count": len(service.active_source_ids(incident["id"]))
        + sum(1 for item in drone_service().assignments(incident["id"]) if item["active"]),
    }


def _org_names() -> dict[int, str]:
    return {
        item["id"]: item["short_name"] or item["name"]
        for item in incident_service().all_organizations()
    }


def _incident_media(incident: dict) -> list[dict]:
    return incident_service().media(incident, media_library.list())


def _detail(user: dict, incident_id: int) -> dict:
    service = incident_service()
    incident = service.require(user, incident_id)
    names = _org_names()
    can_edit = service.can_edit(user, incident)
    sources = []
    for entry in service.sources(incident_id):
        current = _source(entry["source_id"])
        sources.append(entry | {
            "name": current.name if current else entry["source_name"],
            "drone_type": current.drone_type if current else "",
            "exists": current is not None,
            "can_remove": service.can_remove_unit(
                user, incident, current.organization_id if current else None
            ),
        })
    assigned = set(service.active_source_ids(incident_id))
    detail = {
        "incident": incident | {
            "lead_name": names.get(incident["lead_organization_id"], "?"),
            "involved": [
                entry | {
                    "name": names.get(entry["organization_id"], "?"),
                    "can_remove": service.can_remove_unit(user, incident, None),
                }
                for entry in incident["involved"]
            ],
        },
        "participants": service.participants(incident_id),
        "organization_history": [
            entry | {
                "name": names.get(entry["organization_id"], "?"),
                # Beendet, weil diese Wehr die Führung übernommen hat.
                "became_lead": bool(entry["removed_at"])
                and entry["organization_id"] == incident["lead_organization_id"],
            }
            for entry in service.organization_history(incident_id)
        ],
        "sources": sources,
        "log": service.log(incident_id),
        "checklists": [
            {
                key: item[key]
                for key in ("id", "title", "total", "done", "open_required", "items", "template_id")
            }
            for item in ChecklistService(service).for_incident(incident_id)
        ],
        "map_items": [
            {key: item[key] for key in ("id", "name", "status", "status_label", "assignee", "note", "updated_at", "updated_by")}
            for item in _map().items(incident_id)
        ],
        "media": _incident_media(incident),
        "telemetry": drone_service().summary(incident_id),
        "dji_drones": drone_service().deployed(incident_id),
        "can": {
            "edit": can_edit,
            "administer": service.can_administer(user, incident),
            "guest_links": can_edit and may_any(
                user, "guestlinks", OPERATE, incident["organization_ids"]
            ),
        },
    }
    if can_edit:
        detail["organizations"] = service.all_organizations()
        detail["candidates"] = service.candidates(incident)
        detail["available_sources"] = [
            {"id": item.id, "name": item.name, "drone_type": item.drone_type}
            for item in config.sources
            if item.enabled and not item.dji_serial and item.id not in assigned
            and can_use_source(user, item, "drones", OPERATE)
        ]
        detail["checklist_templates"] = [
            {"id": item["id"], "title": item["title"], "item_count": item["item_count"]}
            for item in ChecklistService(service).visible_templates(user)
            if not item["archived"]
        ]
        detail["guest_links"] = [
            link.public() for link in guest_link_store.list()
            if link.incident_id == incident_id
        ] if detail["can"]["guest_links"] else []
    return detail


# ----------------------------------------------------------------------
# Wetter und Benachrichtigung
# ----------------------------------------------------------------------


def capture_weather(incident: dict, actor: str = "System") -> bool:
    settings = config.weather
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
        report = weather_service.report(settings, location["latitude"], location["longitude"])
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
    incident_service().set_weather(incident["id"], snapshot, actor)
    return True


def _announce(incident: dict, user: dict) -> None:
    title = incident["keyword"] or incident["title"] or "Einsatz"
    place = f" · {incident['address']}" if incident["address"] else ""
    kind = "Übung" if incident.get("exercise") else "Einsatz"
    server_event_log.record(
        "info" if incident.get("exercise") else "warning",
        f"🚨 {kind} {incident['code']} angelegt: {title}{place}",
        actor=audit_name(user),
        organization_id=incident["lead_organization_id"],
    )
    push_service.enqueue(
        Notice(
            event="incident_started",
            subject=f"{kind}: {title}",
            body=(incident["address"] or "Neuer Drohneneinsatz") + f" ({incident['code']})",
            incident_id=incident["id"],
            url=f"/#incidents/{incident['id']}",
        )
    )


# ----------------------------------------------------------------------
# Übersicht und Anlegen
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


@router.get("")
async def list_incidents(request: Request) -> dict:
    user = current_account(request)
    service = incident_service()
    items = await run_in_threadpool(service.visible, user)
    lead_ids = allowed_orgs(user, "incidents", OPERATE)
    organizations = await run_in_threadpool(service.all_organizations)
    return {
        "incidents": [_summary(item) for item in items],
        "lead_options": [
            item for item in organizations
            if lead_ids is None or item["id"] in lead_ids
        ],
        "roles": INCIDENT_ROLES,
        "statuses": INCIDENT_STATUS,
        "sources": [
            {"id": item.id, "name": item.name}
            for item in config.sources
            if item.enabled and can_use_source(user, item, "drones", OPERATE)
        ],
    }


@router.post("")
async def create_incident(payload: IncidentCreate, request: Request, background: BackgroundTasks) -> dict:
    user = current_account(request)
    service = incident_service()
    data = payload.model_dump(exclude={"source_ids"})
    incident = await _call(service.create, user, **data)
    for source_id in payload.source_ids:
        source = _source(source_id)
        if source is not None and source.enabled and can_use_source(user, source, "drones", OPERATE):
            incident = await _call(service.add_source, user, incident["id"], source)
    background.add_task(capture_weather, incident, "System")
    await run_in_threadpool(_announce, incident, user)
    return {"success": True, "incident": _summary(incident)}


@router.get("/{incident_id}")
async def get_incident(incident_id: int, request: Request) -> dict:
    user = current_account(request)
    return await _call(_detail, user, incident_id)


@router.patch("/{incident_id}")
async def update_incident(incident_id: int, payload: IncidentUpdate, request: Request) -> dict:
    user = current_account(request)
    changes = payload.model_dump(exclude_unset=True)
    await _call(incident_service().update, user, incident_id, **changes)
    return await _call(_detail, user, incident_id)


class StatusUpdate(BaseModel):
    status: str = Field(max_length=16)
    ended_at: str | None = Field(default=None, max_length=40)


@router.post("/{incident_id}/status")
async def change_status(incident_id: int, payload: StatusUpdate, request: Request) -> dict:
    user = current_account(request)
    incident = await _call(incident_service().set_status, user, incident_id, payload.status, ended_at=payload.ended_at)
    if incident["status"] != "running":
        revoked = await run_in_threadpool(
            guest_link_store.revoke_for_incident, incident_id, "Einsatzende"
        )
        if revoked:
            await run_in_threadpool(
                incident_service().record, incident_id,
                f"{revoked} Gastlink(s) mit dem Einsatzende gesperrt", kind="guest",
            )
    if payload.status == "ended":
        server_event_log.record(
            "info",
            f"🚨 Einsatz {incident['code']} beendet",
            actor=user["username"],
            organization_id=incident["lead_organization_id"],
        )
    return await _call(_detail, user, incident_id)


@router.delete("/{incident_id}")
async def delete_incident(incident_id: int, request: Request) -> dict:
    user = current_account(request)
    incident = await _call(incident_service().delete, user, incident_id)
    await run_in_threadpool(guest_link_store.revoke_for_incident, incident_id, user["username"])
    server_event_log.record(
        "warning",
        f"🚨 Einsatz {incident['code']} gelöscht",
        actor=user["username"],
        organization_id=incident["lead_organization_id"],
    )
    return {"success": True}


# ----------------------------------------------------------------------
# Wehren, Personen, Drohnen, Verlauf
# ----------------------------------------------------------------------


class OrganizationIn(BaseModel):
    organization_id: int


@router.post("/{incident_id}/organizations")
async def add_organization(incident_id: int, payload: OrganizationIn, request: Request) -> dict:
    user = current_account(request)
    await _call(incident_service().add_organization, user, incident_id, payload.organization_id)
    return await _call(_detail, user, incident_id)


@router.delete("/{incident_id}/organizations/{organization_id}")
async def remove_organization(incident_id: int, organization_id: int, request: Request) -> dict:
    user = current_account(request)
    await _call(incident_service().remove_organization, user, incident_id, organization_id)
    return await _call(_detail, user, incident_id)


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


@router.post("/{incident_id}/participants")
async def add_participant(incident_id: int, payload: ParticipantIn, request: Request) -> dict:
    user = current_account(request)
    await _call(incident_service().add_participant, user, incident_id, **payload.model_dump())
    return await _call(_detail, user, incident_id)


@router.patch("/{incident_id}/participants/{participant_id}")
async def update_participant(
    incident_id: int, participant_id: int, payload: ParticipantUpdate, request: Request,
) -> dict:
    user = current_account(request)
    await _call(
        incident_service().update_participant, user, incident_id, participant_id,
        **payload.model_dump(exclude_unset=True),
    )
    return await _call(_detail, user, incident_id)


@router.delete("/{incident_id}/participants/{participant_id}")
async def remove_participant(incident_id: int, participant_id: int, request: Request) -> dict:
    user = current_account(request)
    await _call(incident_service().remove_participant, user, incident_id, participant_id)
    return await _call(_detail, user, incident_id)


class SourceIn(BaseModel):
    source_id: str = Field(max_length=64)


@router.post("/{incident_id}/sources")
async def add_source(incident_id: int, payload: SourceIn, request: Request) -> dict:
    user = current_account(request)
    source = _source(payload.source_id)
    if source is None or not source.enabled:
        raise HTTPException(status_code=422, detail="Unbekannte oder deaktivierte Drohne.")
    if not can_use_source(user, source, "drones", OPERATE):
        raise HTTPException(
            status_code=403,
            detail="Drohnen einer anderen Wehr ordnet deren Drohnenteam zu.",
        )
    await _call(incident_service().add_source, user, incident_id, source)
    return await _call(_detail, user, incident_id)


@router.delete("/{incident_id}/sources/{source_id}")
async def remove_source(incident_id: int, source_id: str, request: Request) -> dict:
    user = current_account(request)
    source = _source(source_id)
    await _call(
        incident_service().remove_source, user, incident_id, source_id,
        organization_id=source.organization_id if source else None,
    )
    return await _call(_detail, user, incident_id)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/{incident_id}/notes")
async def add_note(incident_id: int, payload: NoteIn, request: Request) -> dict:
    user = current_account(request)
    await _call(incident_service().add_note, user, incident_id, payload.text)
    return await _call(_detail, user, incident_id)


@router.post("/{incident_id}/weather")
async def refresh_weather(incident_id: int, request: Request) -> dict:
    user = current_account(request)
    incident = await _call(incident_service().require, user, incident_id, edit=True)
    captured = await run_in_threadpool(capture_weather, incident, display_name(user))
    if not captured:
        raise HTTPException(
            status_code=503,
            detail="Wetter konnte nicht erfasst werden (Wettermodul aus oder nicht erreichbar).",
        )
    return await _call(_detail, user, incident_id)


@router.get("/{incident_id}/media/{name}")
async def incident_media(incident_id: int, name: str, request: Request, download: bool = False):
    user = current_account(request)
    incident = await _call(incident_service().require, user, incident_id)
    items = await run_in_threadpool(_incident_media, incident)
    item = next((entry for entry in items if entry["name"] == name), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Aufnahme gehört nicht zu diesem Einsatz.")
    library = snapshot_library if item["type"] == "snapshot" else recording_library
    file = library.get_file(name)
    if file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden.")
    return FileResponse(
        path=file,
        filename=file.name if download else None,
        media_type="image/jpeg" if item["type"] == "snapshot" else "video/mp4",
    )


# ----------------------------------------------------------------------
# Einsatzkarte (Quadranten)
# ----------------------------------------------------------------------


def map_state(incident: dict, since: int | None = None) -> dict:
    incident_map = _map()
    revision = incident_map.revision(incident["id"]) or 0
    if since is not None and since == revision:
        # Nichts geändert: kleine Antwort für den Abgleich alle paar Sekunden.
        # Der Status gehört dazu: Das Einsatzende zählt die Revision nicht hoch.
        return {
            "incident_id": incident["id"],
            "revision": revision,
            "changed": False,
            "status": incident["status"],
        }
    state = incident_map.state(incident)
    state.update(
        changed=True,
        code=incident["code"],
        keyword=incident["keyword"],
        exercise=bool(incident.get("exercise")),
        status=incident["status"],
    )
    return state


def _map_rights(user: dict, incident: dict) -> dict:
    """Zeichnen nur im laufenden Einsatz, Nachträge nur, solange er „beendet“ ist."""

    can_edit = incident_service().can_edit(user, incident)
    return {
        "can_edit": can_edit and incident["status"] == "running",
        "can_follow_up": can_edit and incident["status"] == "ended",
    }


@router.get("/{incident_id}/map")
async def get_map(incident_id: int, request: Request, since: int | None = None) -> dict:
    user = current_account(request)
    incident = await _call(incident_service().require, user, incident_id)
    state = await run_in_threadpool(map_state, incident, since)
    state.update(_map_rights(user, incident))
    return state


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


class GridIn(BaseModel):
    west: float
    south: float
    east: float
    north: float
    rows: int = Field(ge=1, le=12)
    columns: int = Field(ge=1, le=12)
    prefix: str = Field(default="", max_length=10)


async def _map_response(user: dict, incident_id: int) -> dict:
    incident = await _call(incident_service().require, user, incident_id)
    state = await run_in_threadpool(map_state, incident, None)
    state.update(_map_rights(user, incident))
    return state


@router.post("/{incident_id}/map/items")
async def add_map_item(incident_id: int, payload: MapItemIn, request: Request) -> dict:
    user = current_account(request)
    await _call(_map().add_item, user, incident_id, **payload.model_dump())
    return await _map_response(user, incident_id)


@router.post("/{incident_id}/map/grid")
async def add_map_grid(incident_id: int, payload: GridIn, request: Request) -> dict:
    user = current_account(request)
    await _call(_map().add_grid, user, incident_id, **payload.model_dump())
    return await _map_response(user, incident_id)


@router.patch("/{incident_id}/map/items/{item_id}")
async def update_map_item(incident_id: int, item_id: int, payload: MapItemUpdate, request: Request) -> dict:
    user = current_account(request)
    await _call(_map().update_item, user, incident_id, item_id, **payload.model_dump(exclude_unset=True))
    return await _map_response(user, incident_id)


@router.delete("/{incident_id}/map/items/{item_id}")
async def delete_map_item(incident_id: int, item_id: int, request: Request) -> dict:
    user = current_account(request)
    await _call(_map().delete_item, user, incident_id, item_id)
    return await _map_response(user, incident_id)


@router.put("/{incident_id}/map/position")
async def set_map_position(incident_id: int, payload: PositionUpdate, request: Request) -> dict:
    user = current_account(request)
    await _call(_map().require_editable, user, incident_id)
    await _call(
        incident_service().update, user, incident_id,
        latitude=payload.latitude, longitude=payload.longitude,
    )
    return await _map_response(user, incident_id)


# ----------------------------------------------------------------------
# Einsatz-Gastlinks
# ----------------------------------------------------------------------


class IncidentGuestLinkIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    hours: float = Field(gt=0, le=MAX_HOURS)


def _require_guest_links(user: dict, incident: dict) -> None:
    if not may_any(user, "guestlinks", OPERATE, incident["organization_ids"]):
        raise HTTPException(status_code=403, detail="Dafür fehlt das Recht Gastlinks (Bedienen).")


@router.post("/{incident_id}/guest-links")
async def create_incident_link(incident_id: int, payload: IncidentGuestLinkIn, request: Request) -> dict:
    user = current_account(request)
    incident = await _call(incident_service().require, user, incident_id, edit=True)
    _require_guest_links(user, incident)
    if incident["status"] != "running":
        raise HTTPException(status_code=422, detail="Gastlinks gibt es nur für laufende Einsätze.")
    link, token = await _call(
        guest_link_store.create,
        label=payload.label,
        source_ids=[],
        hours=payload.hours,
        created_by=user["username"],
        organization_id=incident["lead_organization_id"],
        incident_id=incident_id,
    )
    until = time.strftime("%d.%m. %H:%M", time.localtime(link.expires_at))
    await run_in_threadpool(
        incident_service().record, incident_id,
        f"Gastlink „{link.label}“ erstellt (gültig bis {until} Uhr, spätestens bis Einsatzende)",
        actor=display_name(user), kind="guest",
    )
    server_event_log.record(
        "info",
        f"🔗 Einsatz-Gastlink „{link.label}“ für {incident['code']} von {user['username']} erstellt",
        organization_id=incident["lead_organization_id"],
    )
    return {
        "success": True,
        "url": str(request.base_url).rstrip("/") + f"/g/{token}",
        "link": link.public(),
    }


@router.delete("/{incident_id}/guest-links/{link_id}")
async def revoke_incident_link(incident_id: int, link_id: str, request: Request) -> dict:
    user = current_account(request)
    incident = await _call(incident_service().require, user, incident_id, edit=True)
    _require_guest_links(user, incident)
    link = next(
        (item for item in guest_link_store.list() if item.id == link_id and item.incident_id == incident_id),
        None,
    )
    if link is None:
        raise HTTPException(status_code=404, detail="Gastlink nicht gefunden.")
    link = await run_in_threadpool(guest_link_store.revoke, link_id, user["username"])
    await run_in_threadpool(
        incident_service().record, incident_id, f"Gastlink „{link.label}“ gesperrt",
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
async def incident_report(incident_id: int, request: Request):
    user = current_account(request)
    detail = await _call(_detail, user, incident_id)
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


def _export_incident(user: dict, incident_id: int) -> dict:
    """Nur Admins der führenden Wehr, nur beendete Einsätze."""

    service = incident_service()
    incident = service.require(user, incident_id)
    if not service.can_administer(user, incident):
        raise IncidentAccessError("Das Einsatzpaket laden nur Admins der führenden Wehr.")
    if incident["status"] == "running":
        raise IncidentError("Das Einsatzpaket gibt es nach dem Einsatzende.")
    return incident


def _export_files(incident: dict) -> dict[str, list[tuple[dict, Path]]]:
    files: dict[str, list[tuple[dict, Path]]] = {"videos": [], "snapshots": []}
    for item in _incident_media(incident):
        snapshot = item["type"] == "snapshot"
        path = (snapshot_library if snapshot else recording_library).get_file(item["name"])
        if path is not None:
            files["snapshots" if snapshot else "videos"].append((item, path))
    return files


def _export_overview(user: dict, incident_id: int) -> dict:
    incident = _export_incident(user, incident_id)
    return {
        key: {"count": len(items), "bytes": sum(path.stat().st_size for _, path in items)}
        for key, items in _export_files(incident).items()
    } | {"telemetry": bool(drone_service().summary(incident_id))}


@router.get("/{incident_id}/export")
async def export_overview(incident_id: int, request: Request) -> dict:
    """Was im Paket läge, mit Größen."""

    return await _call(_export_overview, current_account(request), incident_id)


def _export_package(user: dict, incident_id: int, videos: bool, snapshots: bool,
                    telemetry: bool) -> tuple[str, list[Entry]]:
    incident = _export_incident(user, incident_id)
    files = _export_files(incident)
    chosen = (files["videos"] if videos else []) + (files["snapshots"] if snapshots else [])
    telemetry = telemetry and bool(drone_service().summary(incident_id))
    parts = ["Bericht", "Verlauf", "Karte"]
    if videos:
        parts.append(f"{len(files['videos'])} Videos")
    if snapshots:
        parts.append(f"{len(files['snapshots'])} Snapshots")
    if telemetry:
        parts.append("Drohnendaten")
    # Vor dem Zusammenstellen, damit der Eintrag selbst im Paket steht.
    incident_service().record(
        incident_id, "Einsatzpaket heruntergeladen: " + ", ".join(parts),
        actor=display_name(user), kind="export",
    )
    detail = _detail(user, incident_id)
    report = templates.get_template("incident_report.html").render(_report_context(
        user, detail,
        (lambda item: f"snapshots/{quote(item['name'])}") if snapshots else None,
    ))
    entries = [
        Entry("bericht.html", text=[report]),
        Entry("verlauf.csv", text=[log_csv(detail["log"])]),
        Entry("karte.geojson", text=[map_geojson(incident, _map().items(incident_id))]),
    ]
    entries += [
        Entry(f"{'snapshots' if item['type'] == 'snapshot' else 'aufnahmen'}/{item['name']}", path=path)
        for item, path in chosen
    ]
    if telemetry:
        entries += [
            Entry("drohnendaten/flugwerte.csv", text=drone_service().export_csv(incident_id)),
            Entry("drohnendaten/alle-daten.jsonl", text=drone_service().export_jsonl(incident_id)),
        ]
    prefix = "uebung" if incident.get("exercise") else "einsatz"
    return f"{prefix}_{incident['code']}", entries


@router.get("/{incident_id}/export.zip")
async def export_package(incident_id: int, request: Request, videos: bool = True,
                         snapshots: bool = True, telemetry: bool = True):
    folder, entries = await _call(
        _export_package, current_account(request), incident_id, videos, snapshots, telemetry)
    return StreamingResponse(
        stream_zip(folder, entries),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{folder}.zip"',
            "Cache-Control": "no-store",
        },
    )
