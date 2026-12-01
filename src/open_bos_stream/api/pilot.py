"""Schnittstelle für die Karte in DJI Pilot 2: Token, Ebenen, Lagebild, WebSocket.

Pilot 2 sendet kein Sitzungs-Cookie, sondern den Token aus ``/dji``
(Kopfzeile ``x-auth-token``, beim WebSocket als Parameter). Er gehört zu
einem Konto und einer Fernsteuerung; beides wird bei jedem Zugriff geprüft.
"""

from __future__ import annotations

import logging
import re
import time

import anyio
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api import deps
from open_bos_stream.api.deps import Account, Auth, Dji
from open_bos_stream.api.dji import AccountRequest, _call
from open_bos_stream.auth.permissions import OPERATE, anywhere, may
from open_bos_stream.auth.roles import PUBLIC, VIEWER, need
from open_bos_stream.dji import accounts, situation
from open_bos_stream.dji.mapsync import PilotMap, changes, refresh_all
from open_bos_stream.incidents.service import IncidentError


router = APIRouter(tags=["DJI Pilot 2 Karte"])
logger = logging.getLogger(__name__)

TOKEN_PURPOSE = "pilot"
# Länger als eine Sitzung: Während eines langen Einsatzes darf die Karte nicht
# unbemerkt stehen bleiben. Entzug: Gerät sperren oder Konto deaktivieren.
TOKEN_SECONDS = 7 * 24 * 60 * 60
# Abstand, in dem der WebSocket nach Änderungen sieht.
PUSH_SECONDS = 3.0
BASE = "/map/api/v1/workspaces/{workspace_id}"


class _HideToken(logging.Filter):
    """Der WebSocket trägt den Token in der Adresse; nie ins Protokoll."""

    PATTERN = re.compile(r"(x-auth-token=)[^&\s\"]+", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                self.PATTERN.sub(r"\1***", item) if isinstance(item, str) else item
                for item in record.args
            )
        if isinstance(record.msg, str):
            record.msg = self.PATTERN.sub(r"\1***", record.msg)
        return True


for _name in ("uvicorn.error", "uvicorn.access"):
    logging.getLogger(_name).addFilter(_HideToken())


# Die Hilfen unten laufen auch im WebSocket (ohne FastAPI-Abhängigkeiten)
# und lesen die Dienste deshalb bei jedem Aufruf über api/deps.py.


def pilot_map() -> PilotMap:
    return PilotMap(deps.incident_service())


def _session(token: str | None) -> tuple[dict, dict] | None:
    """Konto und Fernsteuerung eines Tokens, oder None ohne Zugang."""

    if not deps.dji_runtime().load_config().licensed:
        return None
    auth = deps.auth_service()
    user = auth.verify_token(token, purpose=TOKEN_PURPOSE)
    if user is None:
        return None
    serial = auth.token_claim(token, "serial")
    device = deps.drone_service().device(str(serial or ""))
    if device is None or device["kind"] != "controller" or device["blocked"]:
        return None
    if device["organization_id"]:
        if not may(user, "drones", OPERATE, device["organization_id"]):
            return None
    elif not anywhere(user, "drones", OPERATE):
        return None
    return user, device


@router.post("/api/dji/pilot-token", dependencies=[need(("drones", OPERATE))])
async def pilot_token(payload: AccountRequest, user: Account, dji: Dji, auth: Auth):
    """Token, mit dem diese Fernsteuerung die Karte abruft."""

    serial = payload.serial.strip()
    if not dji.load_config().licensed or not accounts.SERIAL.match(serial):
        raise HTTPException(status_code=422, detail="Für diese Fernsteuerung gibt es keine Karte.")
    await _call(dji.drones().register_controller, user, serial)
    token = await run_in_threadpool(
        lambda: auth.create_token(
            user, purpose=TOKEN_PURPOSE, claims={"serial": serial}, seconds=TOKEN_SECONDS))
    return JSONResponse(
        # Pilot 2 zeigt den Namen an und stellt ihn gezeichneten Elementen
        # voran: die Wehr, nicht die Person (geteiltes Gerät).
        {"token": token, "user_name": dji.drones().unit_name(serial) or dji.load_config().platform_name},
        headers={"Cache-Control": "no-store"},
    )


# ----------------------------------------------------------------------
# HTTP nach der Cloud API: Antworten {code, message, data}
# ----------------------------------------------------------------------


def _answer(data=None, *, status: int = 200, code: int = 0, message: str = "success"):
    return JSONResponse(
        {"code": code, "message": message, "data": {} if data is None else data},
        status_code=status, headers={"Cache-Control": "no-store"},
    )


async def _handle(request: Request, workspace_id: str, action):
    """Token und Arbeitsbereich prüfen, dann ``action(user, controller)``."""

    session = await run_in_threadpool(_session, request.headers.get("x-auth-token"))
    if session is None:
        return _answer(status=401, code=401, message="Anmeldung abgelaufen. Bitte /dji neu öffnen.")
    if workspace_id != deps.dji_runtime().load_config().workspace():
        return _answer(status=404, code=404, message="Unbekannter Arbeitsbereich.")
    try:
        return _answer(await run_in_threadpool(action, *session))
    except LookupError as exc:
        return _answer(status=404, code=404, message=str(exc).strip("'\""))
    except IncidentError as exc:
        return _answer(status=422, code=422, message=str(exc))


class ElementIn(BaseModel):
    id: str = Field(max_length=64)
    name: str = Field(default="", max_length=200)
    resource: dict


class ElementChange(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    content: dict | None = None


@router.get(BASE + "/element-groups", dependencies=[PUBLIC])
async def element_groups(
    workspace_id: str, request: Request, group_id: list[str] | None = Query(default=None),
):
    def load(user, controller):
        service = pilot_map()
        return service.groups(service.snapshot(user), [item for item in group_id or [] if item])

    return await _handle(request, workspace_id, load)


@router.post(BASE + "/element-groups/{group_id}/elements", dependencies=[PUBLIC])
async def create_element(workspace_id: str, group_id: str, payload: ElementIn, request: Request):
    return await _handle(request, workspace_id, lambda user, controller: {
        "id": pilot_map().create(user, controller, group_id, payload.id, payload.name, payload.resource)
    })


@router.put(BASE + "/elements/{element_id}", dependencies=[PUBLIC])
async def update_element(workspace_id: str, element_id: str, payload: ElementChange, request: Request):
    return await _handle(request, workspace_id, lambda user, controller: {
        "id": pilot_map().update(user, element_id, payload.name, payload.content)
    })


@router.delete(BASE + "/elements/{element_id}", dependencies=[PUBLIC])
async def delete_element(workspace_id: str, element_id: str, request: Request):
    return await _handle(request, workspace_id, lambda user, controller: {
        "id": pilot_map().remove(user, element_id)
    })


@router.get("/api/pilot-elements", dependencies=[VIEWER])
async def drawn_elements(user: Account):
    """In Pilot 2 gezeichnete Elemente für die Einsatzkarte (nur lesen)."""

    data = await run_in_threadpool(pilot_map().drawn_features, user)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/manage/api/v1/workspaces/{workspace_id}/devices/topologies", dependencies=[PUBLIC])
async def device_topologies(workspace_id: str, request: Request):
    """Andere Drohnen und geteilte Standorte (Situation Awareness)."""

    return await _handle(request, workspace_id, lambda user, controller: {
        "list": _situation(user, controller)["list"]
    })


def _situation(user: dict, controller: dict) -> dict:
    return situation.Situation(deps.drone_service()).snapshot(user, controller["serial"])


# ----------------------------------------------------------------------
# WebSocket: Änderungen an die Fernsteuerung
# ----------------------------------------------------------------------


async def _push(websocket: WebSocket, token: str) -> None:
    known: dict | None = None
    participants: list = []
    while True:
        session = await run_in_threadpool(_session, token)
        if session is None:
            await websocket.close(code=1008)
            return
        user, controller = session
        try:
            current = await run_in_threadpool(pilot_map().snapshot, user)
        except Exception:
            logger.exception("Kartenstand für Pilot 2 nicht lesbar.")
        else:
            now = int(time.time() * 1000)
            messages = (
                [refresh_all(current, now)] if known is None
                else changes(known, current, controller["serial"], now)
            )
            for message in messages:
                await websocket.send_json(message)
            known = current
        try:
            picture = await run_in_threadpool(_situation, user, controller)
        except Exception:
            logger.exception("Lagebild für Pilot 2 nicht lesbar.")
        else:
            for message in situation.changes(participants, picture, int(time.time() * 1000)):
                await websocket.send_json(message)
            participants = picture["list"]
        await anyio.sleep(PUSH_SECONDS)


async def _drain(websocket: WebSocket) -> None:
    """Nachrichten von Pilot verwerfen und das Trennen bemerken."""

    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/pilot/ws")
async def pilot_socket(websocket: WebSocket):
    token = websocket.query_params.get("x-auth-token", "")
    if await run_in_threadpool(_session, token) is None:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        async with anyio.create_task_group() as group:
            async def until_closed(part, *args) -> None:
                """Endet ein Teil (Trennen, Zugang entzogen), endet beides."""

                try:
                    await part(websocket, *args)
                except (WebSocketDisconnect, RuntimeError, OSError):
                    pass
                group.cancel_scope.cancel()

            group.start_soon(until_closed, _push, token)
            group.start_soon(until_closed, _drain)
    except Exception:
        logger.exception("WebSocket für Pilot 2 abgebrochen.")
