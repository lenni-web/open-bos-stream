"""Fachliche Fehler der Dienste als HTTP-Antworten.

Dienste melden Verstöße mit eigenen Ausnahmen und kennen kein HTTP. Hier
steht an einer Stelle, welcher Fehler welchen Statuscode bekommt. Die
Meldung geht unverändert als ``detail`` an die Oberfläche.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from open_bos_stream.auth.guest_admin import GuestLinkAccessError, GuestLinkNotFoundError
from open_bos_stream.auth.guest_links import GuestLinkError
from open_bos_stream.auth.service import AuthError
from open_bos_stream.org.access import OrgAccessError, OrgNotFoundError
from open_bos_stream.org.service import OrgError

STATUS = (
    (OrgAccessError, 403),
    (OrgNotFoundError, 404),
    # Konflikte mit dem Bestand (Name vergeben, letzte Rolle, …).
    (OrgError, 409),
    (AuthError, 409),
    # Gastlinks: fremde Wehr, unbekannt, ungültige Angaben.
    (GuestLinkAccessError, 403),
    (GuestLinkNotFoundError, 404),
    (GuestLinkError, 422),
)


def install(app: FastAPI) -> None:
    for error, status in STATUS:
        app.add_exception_handler(error, _handler(status))


def _handler(status: int):
    async def handle(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    return handle
