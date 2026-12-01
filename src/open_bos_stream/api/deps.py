"""Gemeinsame Abhängigkeiten der Schnittstellen.

Dienste werden bei jedem Aufruf aus dem Container gelesen und nicht beim
Import gebunden. Router holen sie als FastAPI-Abhängigkeit, am kürzesten
über die ``Annotated``-Typen unten::

    @router.get("/beispiel")
    def beispiel(user: Account, incidents: Incidents) -> dict: ...

Tests tauschen einen Dienst an einer Stelle aus: am Container
(``monkeypatch.setattr(container, "server_event_log", …)``).

Die angemeldete Person setzt ``AuthMiddleware`` in ``request.state.user``;
ob sie die Route überhaupt aufrufen darf, prüfen die Abhängigkeiten aus
``auth/roles.py``. Diese Funktionen liefern sie nur aus.

Umgestellt sind bisher ``api/organizations.py`` und ``api/incidents.py``;
die übrigen Router importieren noch direkt aus dem Container.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from open_bos_stream.auth.guest_links import GuestLinkStore
from open_bos_stream.auth.permissions import is_guest
from open_bos_stream.auth.rate_limit import LoginRateLimiter
from open_bos_stream.auth.service import AuthService
from open_bos_stream.core import container
from open_bos_stream.core.event_log import ServerEventLog
from open_bos_stream.core.models import AppConfig
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.service import IncidentService
from open_bos_stream.incidents.views import IncidentViews
from open_bos_stream.notifications.account_mail import AccountMailService
from open_bos_stream.notifications.push_service import PushService
from open_bos_stream.org.access import OrgAccess
from open_bos_stream.org.service import OrgService

# ---------------------------------------------------------
# Angemeldete Person
# ---------------------------------------------------------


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


# ---------------------------------------------------------
# Dienste aus dem Container
# ---------------------------------------------------------


def runtime_config() -> AppConfig:
    return container.config


def org_service() -> OrgService:
    return container.org_service


def incident_service() -> IncidentService:
    return container.incident_service


def auth_service() -> AuthService:
    return container.auth_service


def event_log() -> ServerEventLog:
    return container.server_event_log


def guest_link_store() -> GuestLinkStore:
    return container.guest_link_store


def push_service() -> PushService:
    return container.push_service


def account_mail_service() -> AccountMailService:
    return container.account_mail_service


def login_rate_limiter() -> LoginRateLimiter:
    return container.login_rate_limiter


# ---------------------------------------------------------
# Zusammengesetzte Dienste
# ---------------------------------------------------------


def org_access(request: Request) -> OrgAccess:
    """Verwaltungsrechte der angemeldeten Person."""

    return OrgAccess(org_service(), current_user(request))


def incident_map() -> IncidentMap:
    return IncidentMap(incident_service())


def incident_views() -> IncidentViews:
    # Erst hier importiert: api/dji.py nutzt selbst diese Abhängigkeiten.
    from open_bos_stream.api.dji import drone_service

    return IncidentViews(
        incidents=incident_service(),
        drones=drone_service(),
        config=container.config,
        guest_links=container.guest_link_store,
        media=container.media_library,
        recordings=container.recording_library,
        snapshots=container.snapshot_library,
    )


# ---------------------------------------------------------
# Kurzformen für Routen-Parameter
# ---------------------------------------------------------

User = Annotated[dict, Depends(current_user)]
Account = Annotated[dict, Depends(current_account)]
Config = Annotated[AppConfig, Depends(runtime_config)]
Orgs = Annotated[OrgService, Depends(org_service)]
Access = Annotated[OrgAccess, Depends(org_access)]
Incidents = Annotated[IncidentService, Depends(incident_service)]
Map = Annotated[IncidentMap, Depends(incident_map)]
Views = Annotated[IncidentViews, Depends(incident_views)]
Auth = Annotated[AuthService, Depends(auth_service)]
EventLog = Annotated[ServerEventLog, Depends(event_log)]
GuestLinks = Annotated[GuestLinkStore, Depends(guest_link_store)]
Push = Annotated[PushService, Depends(push_service)]
AccountMails = Annotated[AccountMailService, Depends(account_mail_service)]
RateLimiter = Annotated[LoginRateLimiter, Depends(login_rate_limiter)]
