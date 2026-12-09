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

Alle Router sind umgestellt außer der eingefrorenen Kiosk-Anzeige
(``api/display.py``, ``api/web_access.py``), die noch direkt aus dem
Container importiert.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from open_bos_stream.auth.guest_admin import GuestLinkAdmin
from open_bos_stream.auth.guest_links import GuestLinkStore
from open_bos_stream.checklists.documents import DocumentStore
from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.auth.permissions import is_guest
from open_bos_stream.auth.rate_limit import LoginRateLimiter
from open_bos_stream.auth.service import AuthService
from open_bos_stream.core import container
from open_bos_stream.core.config import ConfigLoader
from open_bos_stream.core.config_apply import ConfigApplyService
from open_bos_stream.core.event_log import ServerEventLog
from open_bos_stream.core.models import AppConfig
from open_bos_stream.dashboard.service import DashboardService
from open_bos_stream.dji.mapsync import PilotMap
from open_bos_stream.dji.pilot_access import PilotAccess
from open_bos_stream.dji.runtime import DjiRuntime
from open_bos_stream.dji.service import DroneService
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.marks import IncidentMarks, finding_notice
from open_bos_stream.incidents.service import IncidentService
from open_bos_stream.incidents.views import IncidentViews
from open_bos_stream.map.basemaps import BasemapService
from open_bos_stream.map.dipul import DipulService
from open_bos_stream.media.library import MediaLibrary
from open_bos_stream.notifications.account_mail import AccountMailService
from open_bos_stream.notifications.push_service import PushService
from open_bos_stream.notifications.service import NotificationService
from open_bos_stream.org.access import OrgAccess
from open_bos_stream.org.service import OrgService
from open_bos_stream.recording.library import RecordingLibrary
from open_bos_stream.recording.playback import RecordingPlaybackCache
from open_bos_stream.recording.service import RecordingService
from open_bos_stream.snapshot.library import SnapshotLibrary
from open_bos_stream.snapshot.service import SnapshotService
from open_bos_stream.stream.fullscreen_relay import FullscreenRelayManager
from open_bos_stream.stream.service import StreamService
from open_bos_stream.stream_output.service import StreamOutputService
from open_bos_stream.system.administration import SystemAdministrationService
from open_bos_stream.system.health import HealthService
from open_bos_stream.system.info import SystemInfoService
from open_bos_stream.system.load_history import LoadHistory
from open_bos_stream.weather.radar import RadarService
from open_bos_stream.weather.service import WeatherService

# ---------------------------------------------------------
# Angemeldete Person
# ---------------------------------------------------------


def current_user(request: Request) -> dict:
    """Die angemeldete Person, Gäste eingeschlossen."""

    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Anmeldung erforderlich.")
    return user


def optional_user(request: Request) -> dict | None:
    """Die angemeldete Person oder None (öffentliche Seiten)."""

    return getattr(request.state, "user", None)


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


def notification_service() -> NotificationService:
    return container.notification_service


def config_apply_service() -> ConfigApplyService:
    return container.config_apply_service


def recording_service() -> RecordingService:
    return container.recording_service


def recording_library() -> RecordingLibrary:
    return container.recording_library


def playback_cache() -> RecordingPlaybackCache:
    return container.playback_cache


def snapshot_service() -> SnapshotService:
    return container.snapshot_service


def snapshot_library() -> SnapshotLibrary:
    return container.snapshot_library


def media_library() -> MediaLibrary:
    return container.media_library


def stream_service() -> StreamService:
    return container.stream_service


def stream_output_service() -> StreamOutputService:
    return container.stream_output_service


def health_service() -> HealthService:
    return container.health_service


def system_info_service() -> SystemInfoService:
    return container.system_info_service


def load_history() -> LoadHistory:
    return container.load_history


def system_administration_service() -> SystemAdministrationService:
    return container.system_administration_service


def dipul_service() -> DipulService:
    return container.dipul_service


def basemap_service() -> BasemapService:
    return container.basemap_service


def dashboard_service() -> DashboardService:
    return container.dashboard_service


def weather_service() -> WeatherService:
    return container.weather_service


def radar_service() -> RadarService:
    return container.radar_service


def checklist_service() -> ChecklistService:
    return container.checklist_service


def document_store() -> DocumentStore:
    return DocumentStore(container.checklist_service, container.documents_directory)


def dji_runtime() -> DjiRuntime:
    return container.dji


def drone_service() -> DroneService:
    return container.dji.drones()


def config_loader() -> ConfigLoader:
    return container.config_loader


def fullscreen_relay_manager() -> FullscreenRelayManager:
    return container.fullscreen_relay_manager


# ---------------------------------------------------------
# Zusammengesetzte Dienste
# ---------------------------------------------------------


def org_access(request: Request) -> OrgAccess:
    """Verwaltungsrechte der angemeldeten Person."""

    return OrgAccess(org_service(), current_user(request))


def pilot_access() -> PilotAccess:
    """Token der Karte in DJI Pilot 2 (auch im WebSocket zur Laufzeit)."""

    return PilotAccess(auth_service(), dji_runtime())


def guest_admin() -> GuestLinkAdmin:
    return GuestLinkAdmin(guest_link_store(), runtime_config(), incident_service())


def incident_map() -> IncidentMap:
    return IncidentMap(incident_service())


def incident_marks() -> IncidentMarks:
    return IncidentMarks(incident_service())


def pilot_map() -> PilotMap:
    """Karte für Pilot 2 und Übernahmen auf der Einsatzkarte.

    Mit überflogener Fläche, Einsatz der Fernsteuerung und Push-Meldung
    bei Funden aus Pilot 2.
    """

    drones = drone_service()
    return PilotMap(
        incident_service(),
        coverage=drones.coverage_percent,
        incident_for=drones.controller_incident,
        on_finding=lambda incident, mark: push_service().enqueue(finding_notice(incident, mark)),
    )


def incident_views() -> IncidentViews:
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
Marks = Annotated[IncidentMarks, Depends(incident_marks)]
Views = Annotated[IncidentViews, Depends(incident_views)]
Auth = Annotated[AuthService, Depends(auth_service)]
EventLog = Annotated[ServerEventLog, Depends(event_log)]
GuestLinks = Annotated[GuestLinkStore, Depends(guest_link_store)]
GuestAdmin = Annotated[GuestLinkAdmin, Depends(guest_admin)]
Push = Annotated[PushService, Depends(push_service)]
AccountMails = Annotated[AccountMailService, Depends(account_mail_service)]
RateLimiter = Annotated[LoginRateLimiter, Depends(login_rate_limiter)]
Notifications = Annotated[NotificationService, Depends(notification_service)]
ConfigApply = Annotated[ConfigApplyService, Depends(config_apply_service)]
Recordings = Annotated[RecordingService, Depends(recording_service)]
RecordingFiles = Annotated[RecordingLibrary, Depends(recording_library)]
Playback = Annotated[RecordingPlaybackCache, Depends(playback_cache)]
Snapshots = Annotated[SnapshotService, Depends(snapshot_service)]
SnapshotFiles = Annotated[SnapshotLibrary, Depends(snapshot_library)]
MediaFiles = Annotated[MediaLibrary, Depends(media_library)]
Stream = Annotated[StreamService, Depends(stream_service)]
StreamOutputs = Annotated[StreamOutputService, Depends(stream_output_service)]
Health = Annotated[HealthService, Depends(health_service)]
SystemInfo = Annotated[SystemInfoService, Depends(system_info_service)]
LoadHistoryDep = Annotated[LoadHistory, Depends(load_history)]
SystemAdministration = Annotated[SystemAdministrationService, Depends(system_administration_service)]
Dipul = Annotated[DipulService, Depends(dipul_service)]
Basemaps = Annotated[BasemapService, Depends(basemap_service)]
OptionalUser = Annotated[dict | None, Depends(optional_user)]
Dashboard = Annotated[DashboardService, Depends(dashboard_service)]
Weather = Annotated[WeatherService, Depends(weather_service)]
Radar = Annotated[RadarService, Depends(radar_service)]
Checklists = Annotated[ChecklistService, Depends(checklist_service)]
Documents = Annotated[DocumentStore, Depends(document_store)]
Dji = Annotated[DjiRuntime, Depends(dji_runtime)]
Drones = Annotated[DroneService, Depends(drone_service)]
Pilot = Annotated[PilotAccess, Depends(pilot_access)]
ConfigFiles = Annotated[ConfigLoader, Depends(config_loader)]
Fullscreen = Annotated[FullscreenRelayManager, Depends(fullscreen_relay_manager)]
