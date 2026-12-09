"""DJI-Anbindung: Anmeldeseite für Pilot 2, Geräte, Positionen, Export.

Drohnendienst, MQTT-Verbindung und Empfangsstellen hält ``dji/runtime.py``
(eine Instanz im Container, Start und Ende in ``main.lifespan``). Die Routen
holen sie über ``api/deps.py``.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import Account, Config, Dji, Drones, EventLog
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.permissions import (
    MANAGE,
    OPERATE,
    VIEW,
    allowed_orgs,
)
from open_bos_stream.auth.roles import PUBLIC, VIEWER, need
from open_bos_stream.core.paths import TEMPLATES_DIR
from open_bos_stream.dji import accounts
from open_bos_stream.dji.config import public_addresses
from open_bos_stream.dji.runtime import DjiRuntime
from open_bos_stream.incidents.drone_history import drone_history
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError
from open_bos_stream.version import VERSION

router = APIRouter(tags=["DJI und Positionen"])
logger = logging.getLogger(__name__)
templates = Jinja2Templates(directory=TEMPLATES_DIR)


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
async def pilot_config(request: Request, user: Account, dji: Dji, events: EventLog):
    settings = dji.load_config()
    if not settings.licensed:
        raise HTTPException(
            status_code=503,
            detail="Die DJI-Anbindung ist auf dem Server noch nicht eingerichtet.",
        )
    events.record(
        "info", "🛩️ Anmeldung einer DJI-Fernsteuerung gestartet", actor=audit_name(user),
    )
    # Eigene Konten holt die Seite mit der Seriennummer (pilot-account).
    per_device = getattr(settings, "device_accounts", False)
    shared = {} if per_device else {"username": settings.pilot_username, "password": settings.pilot_password}
    return JSONResponse(
        {
            "app_id": settings.app_id,
            "app_key": settings.app_key,
            "license": settings.license,
            "platform_name": settings.platform_name,
            "workspace_id": settings.workspace(),
            # Neutral, bis die Seite die Wehr der Fernsteuerung kennt
            # (pilot-account); kein persönlicher Name auf geteiltem Gerät.
            "workspace_name": settings.platform_name,
            "mqtt": {
                "hosts": public_addresses(settings, request.url.hostname or ""),
                "per_device": per_device,
                **shared,
            },
        },
        headers={"Cache-Control": "no-store"},
    )


class AccountRequest(BaseModel):
    serial: str = Field(max_length=32)


@router.post("/api/dji/pilot-account", dependencies=[need(("drones", OPERATE))])
async def pilot_account(payload: AccountRequest, user: Account, dji: Dji):
    """Broker-Konto dieser Fernsteuerung; jede Anmeldung erneuert das Passwort."""

    serial = payload.serial.strip()
    if not getattr(dji.load_config(), "device_accounts", False) or not accounts.SERIAL.match(serial):
        raise HTTPException(status_code=422, detail="Für diese Fernsteuerung gibt es kein eigenes Konto.")
    await _call(dji.drones().register_controller, user, serial)
    try:
        password = await run_in_threadpool(accounts.create, serial)
    except accounts.AccountError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return JSONResponse(
        {"username": serial, "password": password, "unit_name": dji.drones().unit_name(serial)},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/dji/pilot-live", dependencies=[need(("drones", OPERATE))])
async def pilot_live(payload: AccountRequest, user: Account, dji: Dji):
    """Empfangsadresse, mit der der Pilot das Livebild in Pilot 2 startet."""

    answer = await _call(dji.drones().pilot_live, user, payload.serial.strip())
    return JSONResponse(answer, headers={"Cache-Control": "no-store"})


# ----------------------------------------------------------------------
# Quellen der eigenen Wehr (nur lesen)
# ----------------------------------------------------------------------


def _visible_sources(user: dict, config) -> list:
    """Drohnen der Wehren, deren Drohnen dieses Konto ansehen darf."""

    allowed = allowed_orgs(user, "drones", VIEW)
    return [
        source for source in config.sources
        if allowed is None or source.organization_id in allowed
    ]


@router.get("/api/drones/sources", dependencies=[VIEWER])
async def own_sources(user: Account, drones: Drones, config: Config) -> dict:
    """Name, Typ und Wehr – bewusst ohne Adressen und Sende-Schlüssel."""

    service = drones.incidents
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
            for source in _visible_sources(user, config) if not source.dji_serial
        ]
    }


@router.get("/api/drones/history", dependencies=[VIEWER])
async def history(user: Account, drones: Drones, config: Config) -> dict:
    """Einsätze je Drohne mit Datum und beteiligten Personen."""

    sources = [source.id for source in _visible_sources(user, config)]

    def load() -> dict:
        serials = [item["serial"] for item in drones.devices(user) if item["kind"] == "aircraft"]
        return drone_history(drones.incidents, user, source_ids=sources, serials=serials)

    return await run_in_threadpool(load)


# ----------------------------------------------------------------------
# Geräte
# ----------------------------------------------------------------------


class DeviceUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    organization_id: int | None = None
    blocked: bool | None = None


async def _devices(dji: DjiRuntime, user: dict) -> dict:
    return await run_in_threadpool(dji.device_overview, user)


@router.get("/api/dji/devices", dependencies=[VIEWER])
async def list_devices(user: Account, dji: Dji) -> dict:
    return await _devices(dji, user)


@router.patch("/api/dji/devices/{serial}", dependencies=[need(("drones", MANAGE))])
async def update_device(serial: str, payload: DeviceUpdate, user: Account, dji: Dji) -> dict:
    await _call(dji.drones().update_device, user, serial, **payload.model_dump(exclude_unset=True))
    if payload.blocked:
        await run_in_threadpool(dji.drop_account, serial)
    await _call(dji.sync_receiver, serial)
    return await _devices(dji, user)


@router.delete("/api/dji/devices/{serial}", dependencies=[need(("drones", MANAGE))])
async def delete_device(serial: str, user: Account, dji: Dji) -> dict:
    device = await run_in_threadpool(dji.drones().device, serial)
    await _call(dji.drones().delete_device, user, serial)
    await run_in_threadpool(dji.drop_account, serial)
    if device:
        await run_in_threadpool(dji.receivers().remove, device["source_id"])
    return await _devices(dji, user)


class LiveSettings(BaseModel):
    enabled: bool | None = None
    profile: str | None = Field(default=None, max_length=40)
    record: bool | None = None
    autostart: bool | None = None
    quality: int | None = Field(default=None, ge=0, le=4)


@router.put("/api/dji/devices/{serial}/live", dependencies=[VIEWER])
async def live_settings(serial: str, payload: LiveSettings, user: Account, dji: Dji) -> dict:
    await _call(dji.apply_live_settings, user, serial, payload.model_dump(exclude_unset=True))
    return await _devices(dji, user)


@router.post("/api/dji/devices/{serial}/live/start", dependencies=[VIEWER])
async def start_live(serial: str, user: Account, dji: Dji) -> dict:
    await _call(dji.drones().start_live, user, serial)
    return await _devices(dji, user)


@router.post("/api/dji/devices/{serial}/live/stop", dependencies=[VIEWER])
async def stop_live(serial: str, user: Account, dji: Dji) -> dict:
    await _call(dji.drones().stop_live, user, serial)
    return await _devices(dji, user)


@router.get("/api/dji/live", dependencies=[VIEWER])
async def live_drones(user: Account, drones: Drones, after: int = 0) -> dict:
    """Aktuell sendende Drohnen für die Karte ohne gewählten Einsatz."""

    devices = await run_in_threadpool(drones.devices, user)
    flying = [
        {"serial": item["serial"], "name": item["name"] or item["model"], "state": item["state"]}
        | drones.flight(item["serial"], max(0, after))
        for item in devices
        if item["kind"] == "aircraft" and item["state"]["online"] and "latitude" in item["state"]
    ]
    last = max((drone.pop("last") for drone in flying), default=after)
    return {"drones": flying, "last": last}


# ----------------------------------------------------------------------
# Einsatz: Positionen, Zuordnung, Standort, Export
# ----------------------------------------------------------------------


class LocationIn(BaseModel):
    latitude: float
    longitude: float
    accuracy: float | None = None
    # Sekunden seit der Messung auf dem Gerät.
    age: float | None = None


@router.get("/api/incidents/{incident_id}/drones", dependencies=[VIEWER])
async def incident_drone_list(incident_id: int, user: Account, drones: Drones) -> dict:
    return await _call(drones.incident_overview, user, incident_id)


@router.post("/api/incidents/{incident_id}/drones/{serial}", dependencies=[VIEWER])
async def assign_drone(incident_id: int, serial: str, user: Account, drones: Drones) -> dict:
    await _call(drones.assign, user, incident_id, serial)
    return await _call(drones.incident_overview, user, incident_id)


@router.delete("/api/incidents/{incident_id}/drones/{serial}", dependencies=[VIEWER])
async def release_drone(incident_id: int, serial: str, user: Account, drones: Drones) -> dict:
    await _call(drones.release, user, incident_id, serial)
    return await _call(drones.incident_overview, user, incident_id)


@router.get("/api/incidents/{incident_id}/positions", dependencies=[VIEWER])
async def incident_positions(incident_id: int, user: Account, dji: Dji, after: int = 0) -> dict:
    service = dji.drones()
    incident = await _call(service.incidents.require, user, incident_id)
    return await run_in_threadpool(
        lambda: service.positions(incident, after=max(0, after))
        | {"streams": dji.incident_streams(incident, user)})


@router.put("/api/incidents/{incident_id}/location", dependencies=[VIEWER])
async def share_location(incident_id: int, payload: LocationIn, user: Account, drones: Drones) -> dict:
    await _call(
        drones.share_location, user, incident_id,
        payload.latitude, payload.longitude, payload.accuracy, payload.age,
    )
    return {"success": True}


@router.delete("/api/incidents/{incident_id}/location", dependencies=[VIEWER])
async def stop_location(incident_id: int, user: Account, drones: Drones) -> dict:
    drones.stop_sharing(user, incident_id)
    return {"success": True}


async def _export(incident_id: int, user: dict, service, kind: str) -> StreamingResponse:
    incident = await _call(service.incidents.require, user, incident_id)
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
async def export_csv(incident_id: int, user: Account, drones: Drones):
    return await _export(incident_id, user, drones, "csv")


@router.get("/api/incidents/{incident_id}/telemetry.jsonl", dependencies=[VIEWER])
async def export_jsonl(incident_id: int, user: Account, drones: Drones):
    return await _export(incident_id, user, drones, "jsonl")
