"""DJI-Anbindung: Anmeldeseite für Pilot 2, Geräte, Positionen, Export."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.auth.identity import display_name
from open_bos_stream.api.deps import current_account, incident_service
from open_bos_stream.core.paths import TEMPLATES_DIR
from open_bos_stream.auth.permissions import (
    MANAGE,
    OPERATE,
    VIEW,
    allowed_orgs,
    may,
)
from open_bos_stream.auth.roles import PUBLIC, VIEWER, need
from open_bos_stream.core.container import (
    config,
    config_apply_service,
    server_event_log,
)
from open_bos_stream.core.config_apply import ConfigApplyError
from open_bos_stream.core.models import SOURCE_PROFILE_IDS
from open_bos_stream.dji import accounts
from open_bos_stream.dji.config import load_config, public_addresses
from open_bos_stream.dji.mqtt import BrokerClient
from open_bos_stream.dji.receiver import Receivers
from open_bos_stream.dji.service import DroneService
from open_bos_stream.incidents.drone_history import drone_history
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError
from open_bos_stream.version import VERSION

router = APIRouter(tags=["DJI und Positionen"])
logger = logging.getLogger(__name__)
templates = Jinja2Templates(directory=TEMPLATES_DIR)

_instance: DroneService | None = None
_broker: BrokerClient | None = None


def drone_service() -> DroneService:
    global _instance
    incidents = incident_service()
    if _instance is None or _instance.incidents is not incidents:
        _instance = DroneService(incidents)
        _instance.source_lookup = lambda source_id: next(
            (item for item in config.sources if item.id == source_id), None)
        _instance.rtmp_host = lambda: load_config().public_host
        _instance.publish = lambda topic, payload: bool(_broker and _broker.publish(topic, payload))
    return _instance


def start_broker() -> None:
    """Beim Anwendungsstart: nur mit eingerichteter ``config/dji.yaml``."""

    global _broker
    dji = load_config()
    if not dji.enabled:
        return
    service = drone_service()
    service.purge()
    try:
        adopt_linked_sources()
    except Exception:
        logger.exception("Verknüpfte Livebilder nicht übernommen.")
    _broker = BrokerClient(dji, lambda topic, payload: drone_service().handle(topic, payload))
    _broker.start()


def receivers() -> Receivers:
    return Receivers(config_apply_service, config)


def adopt_linked_sources() -> None:
    """Bis 0.27.1 von Hand verknüpfte Drohnen als Empfangsstelle übernehmen."""

    for device in drone_service()._all_devices():
        source = receivers().get(device["source_id"])
        if source is not None and not source.dji_serial:
            receivers().save(device)


def _sync_receiver(serial: str) -> None:
    """Name und Wehr der Empfangsstelle mit der Drohne führen."""

    device = drone_service().device(serial)
    if device is None or receivers().get(device["source_id"]) is None:
        return
    changes = {"name": device["name"] or device["model"], "organization_id": device["organization_id"]}
    if not device["organization_id"]:
        changes["enabled"] = False
    receivers().save(device, **changes)


def stop_broker() -> None:
    global _broker
    if _broker is not None:
        _broker.stop()
        _broker = None


async def _call(function, *args, **kwargs):
    try:
        return await run_in_threadpool(lambda: function(*args, **kwargs))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
    except IncidentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except IncidentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ----------------------------------------------------------------------
# Anmeldung der Fernsteuerung
# ----------------------------------------------------------------------


@router.get("/dji", response_class=HTMLResponse, dependencies=[PUBLIC])
async def pilot_page(request: Request):
    """Seite für Pilot 2; enthält selbst keine Zugangsdaten."""

    return templates.TemplateResponse(
        request=request, name="dji_pilot.html", context={"version": VERSION},
    )


@router.get("/api/dji/pilot-config", dependencies=[need(("drones", OPERATE))])
async def pilot_config(request: Request):
    user = current_account(request)
    dji = load_config()
    if not dji.licensed:
        raise HTTPException(
            status_code=503,
            detail="Die DJI-Anbindung ist auf dem Server noch nicht eingerichtet.",
        )
    server_event_log.record(
        "info", "🛩️ Anmeldung einer DJI-Fernsteuerung gestartet", actor=user["username"],
    )
    # Eigene Konten holt die Seite mit der Seriennummer (pilot-account).
    per_device = getattr(dji, "device_accounts", False)
    shared = {} if per_device else {"username": dji.pilot_username, "password": dji.pilot_password}
    return JSONResponse(
        {
            "app_id": dji.app_id,
            "app_key": dji.app_key,
            "license": dji.license,
            "platform_name": dji.platform_name,
            "workspace_id": dji.workspace(),
            "workspace_name": display_name(user),
            "mqtt": {
                "hosts": public_addresses(dji, request.url.hostname or ""),
                "per_device": per_device,
                **shared,
            },
        },
        headers={"Cache-Control": "no-store"},
    )


class AccountRequest(BaseModel):
    serial: str = Field(max_length=32)


@router.post("/api/dji/pilot-account", dependencies=[need(("drones", OPERATE))])
async def pilot_account(payload: AccountRequest, request: Request):
    """Broker-Konto dieser Fernsteuerung; jede Anmeldung erneuert das Passwort."""

    user = current_account(request)
    serial = payload.serial.strip()
    if not getattr(load_config(), "device_accounts", False) or not accounts.SERIAL.match(serial):
        raise HTTPException(status_code=422, detail="Für diese Fernsteuerung gibt es kein eigenes Konto.")
    await _call(drone_service().register_controller, user, serial)
    try:
        password = await run_in_threadpool(accounts.create, serial)
    except accounts.AccountError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return JSONResponse(
        {"username": serial, "password": password}, headers={"Cache-Control": "no-store"},
    )


async def _drop_account(serial: str) -> None:
    """Zugang einer gesperrten oder entfernten Fernsteuerung löschen."""

    if getattr(load_config(), "device_accounts", False) and accounts.SERIAL.match(serial):
        try:
            await run_in_threadpool(accounts.remove, serial)
        except accounts.AccountError:
            pass  # Bereits protokolliert; die Anwendung ignoriert das Gerät.


# ----------------------------------------------------------------------
# Quellen der eigenen Wehr (nur lesen)
# ----------------------------------------------------------------------


def _visible_sources(user: dict) -> list:
    """Drohnen der Wehren, deren Drohnen dieses Konto ansehen darf."""

    allowed = allowed_orgs(user, "drones", VIEW)
    return [
        source for source in config.sources
        if allowed is None or source.organization_id in allowed
    ]


@router.get("/api/drones/sources", dependencies=[VIEWER])
async def own_sources(request: Request) -> dict:
    """Name, Typ und Wehr – bewusst ohne Adressen und Sende-Schlüssel."""

    user = current_account(request)
    service = drone_service().incidents
    return {
        "sources": [
            {
                "id": source.id,
                "name": source.name,
                "drone_type": source.drone_type,
                "enabled": source.enabled,
                "organization_name": (
                    await run_in_threadpool(service.organization_label, source.organization_id)
                    if source.organization_id else ""
                ),
            }
            # Empfangsstellen der DJI-Drohnen stehen bei der DJI-Drohne.
            for source in _visible_sources(user) if not source.dji_serial
        ]
    }


@router.get("/api/drones/history", dependencies=[VIEWER])
async def history(request: Request) -> dict:
    """Einsätze je Drohne mit Datum und beteiligten Personen."""

    user = current_account(request)
    sources = [source.id for source in _visible_sources(user)]

    def load() -> dict:
        service = drone_service()
        serials = [item["serial"] for item in service.devices(user) if item["kind"] == "aircraft"]
        return drone_history(service.incidents, user, source_ids=sources, serials=serials)

    return await run_in_threadpool(load)


# ----------------------------------------------------------------------
# Geräte
# ----------------------------------------------------------------------


class DeviceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    organization_id: int | None = None
    blocked: bool | None = None


def _receiver_view(device: dict) -> dict:
    """Livebild-Einstellungen der Drohne, ohne Adresse und Schlüssel."""

    source = receivers().get(device.get("source_id"))
    quality = device.get("live_quality") or 0
    if source is None:
        return {"enabled": False, "profile": "direct", "record": True, "quality": quality}
    return {"enabled": source.enabled, "profile": source.profile,
            "record": source.incident_recording, "quality": quality}


async def _devices(user: dict) -> dict:
    service = drone_service()
    dji = load_config()
    organizations = await run_in_threadpool(service.incidents.all_organizations)
    managed = allowed_orgs(user, "drones", MANAGE)
    return {
        "devices": [
            item | {"receiver": _receiver_view(item)}
            for item in await run_in_threadpool(service.devices, user)
        ],
        "organizations": [
            {"id": item["id"], "name": item["short_name"] or item["name"]}
            for item in organizations if managed is None or item["id"] in managed
        ],
        "organization_names": {item["id"]: item["short_name"] or item["name"] for item in organizations},
        "profiles": [item for item in SOURCE_PROFILE_IDS if item not in config.hidden_source_profiles],
        "configured": dji.licensed,
        "broker_connected": bool(_broker and _broker.connected),
    }


@router.get("/api/dji/devices", dependencies=[VIEWER])
async def list_devices(request: Request) -> dict:
    return await _devices(current_account(request))


@router.patch("/api/dji/devices/{serial}", dependencies=[need(("drones", MANAGE))])
async def update_device(serial: str, payload: DeviceUpdate, request: Request) -> dict:
    user = current_account(request)
    await _call(drone_service().update_device, user, serial, **payload.model_dump(exclude_unset=True))
    if payload.blocked:
        await _drop_account(serial)
    await _call(_sync_receiver, serial)
    return await _devices(user)


@router.delete("/api/dji/devices/{serial}", dependencies=[need(("drones", MANAGE))])
async def delete_device(serial: str, request: Request) -> dict:
    user = current_account(request)
    device = await run_in_threadpool(drone_service().device, serial)
    await _call(drone_service().delete_device, user, serial)
    await _drop_account(serial)
    if device:
        await run_in_threadpool(receivers().remove, device["source_id"])
    return await _devices(user)


class LiveSettings(BaseModel):
    enabled: bool | None = None
    profile: str | None = Field(default=None, max_length=40)
    record: bool | None = None
    autostart: bool | None = None
    quality: int | None = Field(default=None, ge=0, le=4)


class LensIn(BaseModel):
    lens: str = Field(max_length=16)


def _apply_live(user: dict, serial: str, changes: dict) -> None:
    service = drone_service()
    device = service.device(serial)
    if device is None or device["kind"] != "aircraft" or not service.can_see(user, device):
        raise LookupError("Drohne nicht gefunden.")
    autostart = changes.pop("autostart", None)
    quality = changes.pop("quality", None)
    settings = {key: value for key, value in changes.items() if value is not None}
    if settings:
        if not service.can_manage(user, device):
            raise IncidentAccessError("Das Livebild richten Admins der Wehr ein.")
        if not device["organization_id"]:
            raise IncidentError("Bitte die Drohne zuerst einer Wehr zuordnen.")
        values = {}
        profile = settings.get("profile")
        if profile:
            if profile not in SOURCE_PROFILE_IDS or profile in config.hidden_source_profiles:
                raise IncidentError("Dieses Empfangsprofil ist nicht freigegeben.")
            values["profile"] = profile
        if "enabled" in settings:
            values["enabled"] = settings["enabled"]
        if "record" in settings:
            values["incident_recording"] = settings["record"]
        if receivers().get(device["source_id"]) is None and not settings.get("enabled"):
            raise IncidentError("Bitte zuerst das Livebild einschalten.")
        if settings.get("enabled") is False:
            if service.live.view(serial, service.clock())["status"] in ("starting", "live"):
                try:
                    service.stop_live(user, serial)
                except (IncidentError, IncidentAccessError):
                    pass  # Ausschalten gelingt auch ohne erreichbare Fernsteuerung.
            service.set_live(user, serial, autostart=False)
        try:
            source_id = receivers().save(device, **values)
        except (ConfigApplyError, ValueError) as exc:
            raise IncidentError(f"Livebild nicht eingerichtet: {exc}") from exc
        service.set_live(user, serial, source_id=source_id)
    if autostart is not None:
        service.set_live(user, serial, autostart=autostart)
    if quality is not None:
        service.set_quality(user, serial, quality)


@router.put("/api/dji/devices/{serial}/live", dependencies=[VIEWER])
async def live_settings(serial: str, payload: LiveSettings, request: Request) -> dict:
    user = current_account(request)
    await _call(_apply_live, user, serial, payload.model_dump(exclude_unset=True))
    return await _devices(user)


@router.post("/api/dji/devices/{serial}/live/start", dependencies=[VIEWER])
async def start_live(serial: str, request: Request) -> dict:
    user = current_account(request)
    await _call(drone_service().start_live, user, serial)
    return await _devices(user)


@router.post("/api/dji/devices/{serial}/live/stop", dependencies=[VIEWER])
async def stop_live(serial: str, request: Request) -> dict:
    user = current_account(request)
    await _call(drone_service().stop_live, user, serial)
    return await _devices(user)


@router.post("/api/dji/devices/{serial}/live/lens", dependencies=[VIEWER])
async def change_lens(serial: str, payload: LensIn, request: Request) -> dict:
    user = current_account(request)
    await _call(drone_service().set_lens, user, serial, payload.lens)
    return await _devices(user)


@router.get("/api/dji/live", dependencies=[VIEWER])
async def live_drones(request: Request, after: int = 0) -> dict:
    """Aktuell sendende Drohnen für die Karte ohne gewählten Einsatz."""

    service = drone_service()
    devices = await run_in_threadpool(service.devices, current_account(request))
    drones = [
        {"serial": item["serial"], "name": item["name"] or item["model"], "state": item["state"]}
        | service.flight(item["serial"], max(0, after))
        for item in devices
        if item["kind"] == "aircraft" and item["state"]["online"] and "latitude" in item["state"]
    ]
    last = max((drone.pop("last") for drone in drones), default=after)
    return {"drones": drones, "last": last}


# ----------------------------------------------------------------------
# Einsatz: Positionen, Zuordnung, Standort, Export
# ----------------------------------------------------------------------


class LocationIn(BaseModel):
    latitude: float
    longitude: float
    accuracy: float | None = None
    # Sekunden seit der Messung auf dem Gerät.
    age: float | None = None


def _incident_drones(user: dict, incident_id: int) -> dict:
    service = drone_service()
    incident = service.incidents.require(user, incident_id)
    can_edit = service.incidents.can_edit(user, incident)
    assignments = service.assignments(incident_id)
    live = {item["serial"]: item for item in service.devices(user)}
    for entry in assignments:
        entry["state"] = (live.get(entry["serial"]) or {}).get("state") or {"online": False}
        entry["can_release"] = service.can_release(user, incident, entry["serial"])
        device = live.get(entry["serial"]) or {}
        entry["source_id"] = device.get("source_id")
        entry["live"] = device.get("live") or {"status": "stopped", "message": ""}
        entry["can_operate"] = bool(device.get("can_operate"))
    available = []
    if can_edit and incident["status"] == "running":
        active = {entry["serial"] for entry in assignments if entry["active"]}
        available = [
            {"serial": item["serial"], "name": item["name"] or item["model"], "online": item["state"]["online"]}
            for item in live.values()
            if item["kind"] == "aircraft" and not item["blocked"] and item["organization_id"]
            and item["serial"] not in active and may(user, "drones", OPERATE, item["organization_id"])
        ]
    return {
        "drones": assignments,
        "summary": service.summary(incident_id),
        "available": available,
        "can_edit": can_edit,
        "running": incident["status"] == "running",
    }


@router.get("/api/incidents/{incident_id}/drones", dependencies=[VIEWER])
async def incident_drone_list(incident_id: int, request: Request) -> dict:
    return await _call(_incident_drones, current_account(request), incident_id)


@router.post("/api/incidents/{incident_id}/drones/{serial}", dependencies=[VIEWER])
async def assign_drone(incident_id: int, serial: str, request: Request) -> dict:
    user = current_account(request)
    await _call(drone_service().assign, user, incident_id, serial)
    return await _call(_incident_drones, user, incident_id)


@router.delete("/api/incidents/{incident_id}/drones/{serial}", dependencies=[VIEWER])
async def release_drone(incident_id: int, serial: str, request: Request) -> dict:
    user = current_account(request)
    await _call(drone_service().release, user, incident_id, serial)
    return await _call(_incident_drones, user, incident_id)


def incident_streams(incident: dict, user: dict | None = None) -> list[dict]:
    """Livebilder des laufenden Einsatzes für die Einsatzkarte.

    Mit ``user`` kommt zu bedienbaren DJI-Drohnen die Steuerung von Linse und
    Qualität dazu (nicht für Gastlinks).
    """

    if incident["status"] != "running":
        return []
    active = set(drone_service().incidents.active_source_ids(incident["id"]))
    controls = {}
    if user is not None:
        controls = {
            item["source_id"]: {
                "serial": item["serial"], "lenses": item["lenses"],
                "lens": item["live"]["lens"], "quality": item["live_quality"],
            }
            for item in drone_service().devices(user)
            if item["kind"] == "aircraft" and item["source_id"] and item["can_operate"]
        }
    return [
        {"source_id": source.id, "name": source.name, "viewer_path": source.viewer_path}
        | ({"dji": controls[source.id]} if source.id in controls else {})
        for source in config.sources if source.enabled and source.id in active
    ]


@router.get("/api/incidents/{incident_id}/positions", dependencies=[VIEWER])
async def incident_positions(incident_id: int, request: Request, after: int = 0) -> dict:
    service = drone_service()
    user = current_account(request)
    incident = await _call(service.incidents.require, user, incident_id)
    return await run_in_threadpool(
        lambda: service.positions(incident, after=max(0, after))
        | {"streams": incident_streams(incident, user)})


@router.put("/api/incidents/{incident_id}/location", dependencies=[VIEWER])
async def share_location(incident_id: int, payload: LocationIn, request: Request) -> dict:
    await _call(
        drone_service().share_location, current_account(request), incident_id,
        payload.latitude, payload.longitude, payload.accuracy, payload.age,
    )
    return {"success": True}


@router.delete("/api/incidents/{incident_id}/location", dependencies=[VIEWER])
async def stop_location(incident_id: int, request: Request) -> dict:
    drone_service().stop_sharing(current_account(request), incident_id)
    return {"success": True}


async def _export(incident_id: int, request: Request, kind: str) -> StreamingResponse:
    service = drone_service()
    incident = await _call(service.incidents.require, current_account(request), incident_id)
    rows, media_type = (
        (service.export_csv, "text/csv; charset=utf-8") if kind == "csv"
        else (service.export_jsonl, "application/x-ndjson")
    )
    name = f"drohnendaten_{incident['code']}.{kind}"
    return StreamingResponse(
        rows(incident_id),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/api/incidents/{incident_id}/telemetry.csv", dependencies=[VIEWER])
async def export_csv(incident_id: int, request: Request):
    return await _export(incident_id, request, "csv")


@router.get("/api/incidents/{incident_id}/telemetry.jsonl", dependencies=[VIEWER])
async def export_jsonl(incident_id: int, request: Request):
    return await _export(incident_id, request, "jsonl")
