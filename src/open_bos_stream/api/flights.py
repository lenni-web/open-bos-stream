"""Flugbuch und Akkus der DJI-Drohnen.

Rechte prüft der Drohnendienst (``dji/drones/flights.py``): eigene Flüge
sieht jede Person, Flüge der Wehr alle mit Einsicht in deren Drohnen,
Korrekturen nehmen Admins der Wehr vor.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import Account, Drones
from open_bos_stream.auth.permissions import MANAGE
from open_bos_stream.auth.roles import VIEWER, need
from open_bos_stream.dji.drones.base import stamp
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError

router = APIRouter(tags=["Flugbuch"], dependencies=[VIEWER])


async def _call(function, *args, **kwargs):
    try:
        return await run_in_threadpool(lambda: function(*args, **kwargs))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
    except IncidentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except IncidentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _day(value: str | None, *, end: bool = False) -> str | None:
    """``JJJJ-MM-TT`` (Ortszeit) als Zeitstempel zum Vergleichen."""

    if not value:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Datum im Format JJJJ-MM-TT angeben.") from exc
    moment = datetime.combine(day + timedelta(days=1) if end else day, datetime.min.time()).astimezone()
    return stamp(moment)


def _filters(user: dict, serial: str | None, pilot: str | None, organization_id: int | None,
             since: str | None, until: str | None) -> dict:
    pilot_user_id = None
    if pilot == "me":
        pilot_user_id = user.get("user_id")
    elif pilot:
        try:
            pilot_user_id = int(pilot)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Unbekannter Pilot.") from exc
    return {
        "serial": serial or None,
        "pilot_user_id": pilot_user_id,
        "organization_id": organization_id,
        "since": _day(since),
        "until": _day(until, end=True),
    }


@router.get("/api/flights")
async def flight_log(
    user: Account, drones: Drones, serial: str | None = None, pilot: str | None = None,
    organization_id: int | None = None, since: str | None = None, until: str | None = None,
) -> dict:
    filters = _filters(user, serial, pilot, organization_id, since, until)
    return await _call(drones.flight_log, user, **filters)


@router.get("/api/flights.csv")
async def flight_log_csv(
    user: Account, drones: Drones, serial: str | None = None, pilot: str | None = None,
    organization_id: int | None = None, since: str | None = None, until: str | None = None,
):
    filters = _filters(user, serial, pilot, organization_id, since, until)
    lines = await _call(lambda: list(drones.flights_csv(user, **filters)))
    return StreamingResponse(
        iter(lines),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="flugbuch.csv"', "Cache-Control": "no-store"},
    )


@router.get("/api/flights/mine")
async def my_flights(user: Account, drones: Drones, days: int = 365) -> dict:
    """Eigene Flüge der letzten ``days`` Tage (für „Mein Konto“)."""

    since = stamp(datetime.now().astimezone() - timedelta(days=max(1, min(days, 3650))))
    return await _call(drones.my_flights, user, since)


class FlightUpdate(BaseModel):
    pilot_user_id: int | None = None
    note: str | None = Field(default=None, max_length=300)


@router.patch("/api/flights/{flight_id}")
async def update_flight(flight_id: int, payload: FlightUpdate, user: Account, drones: Drones) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    return await _call(drones.update_flight, user, flight_id, **changes)


@router.get("/api/flights/{flight_id}/pilots")
async def pilot_choices(flight_id: int, user: Account, drones: Drones) -> dict:
    return {"pilots": await _call(drones.pilot_choices, user, flight_id)}


# ----------------------------------------------------------------------
# Akkus
# ----------------------------------------------------------------------


@router.get("/api/drones/batteries")
async def battery_list(user: Account, drones: Drones) -> dict:
    return {"batteries": await _call(drones.battery_list, user)}


class BatteryUpdate(BaseModel):
    reset: bool = False
    note: str | None = Field(default=None, max_length=300)
    retired: bool | None = None


@router.patch("/api/drones/batteries/{serial}", dependencies=[need(("drones", MANAGE))])
async def update_battery(serial: str, payload: BatteryUpdate, user: Account, drones: Drones) -> dict:
    return await _call(drones.update_battery, user, serial, **payload.model_dump())
