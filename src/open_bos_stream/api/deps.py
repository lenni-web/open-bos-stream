"""Gemeinsame Abhängigkeiten der Schnittstellen.

Dienste werden bei jedem Aufruf aus dem Container gelesen und nicht beim
Import gebunden. So lassen sie sich als FastAPI-Abhängigkeit (``Depends``)
nutzen und in Tests an einer Stelle austauschen.

Die angemeldete Person setzt ``AuthMiddleware`` in ``request.state.user``;
ob sie die Route überhaupt aufrufen darf, prüfen die Abhängigkeiten aus
``auth/roles.py``. Diese Funktionen liefern sie nur aus.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from open_bos_stream.auth.permissions import is_guest
from open_bos_stream.core import container
from open_bos_stream.incidents.service import IncidentService
from open_bos_stream.org.service import OrgService


def org_service() -> OrgService:
    return container.org_service


def incident_service() -> IncidentService:
    return container.incident_service


def current_user(request: Request) -> dict:
    """Die angemeldete Person, Gäste eingeschlossen."""

    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Anmeldung erforderlich.")
    return user


def current_account(request: Request) -> dict:
    """Die angemeldete Person mit eigenem Konto (keine Gastsitzung)."""

    user = current_user(request)
    if is_guest(user):
        raise HTTPException(status_code=403, detail="Nur für angemeldete Konten.")
    return user
