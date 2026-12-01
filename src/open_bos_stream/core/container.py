"""
Application Container

Erzeugt alle Singleton-Services der Anwendung.
"""

from pathlib import Path

from open_bos_stream.core.config import ConfigLoader
from open_bos_stream.core.config_apply import ConfigApplyService
from open_bos_stream.core.config_preflight import ConfigPreflightValidator
from open_bos_stream.core.paths import config_path
from open_bos_stream.core.process import ProcessRunner

from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.dashboard.service import DashboardService
from open_bos_stream.dji.runtime import DjiRuntime
from open_bos_stream.map.basemaps import BasemapService
from open_bos_stream.map.dipul import DipulService
from open_bos_stream.map.tile_cache import TileDiskCache
from open_bos_stream.display.manager import DisplayManager
from open_bos_stream.web_access.manager import WebAccessManager
from open_bos_stream.mediamtx.client import MediaMTXClient
from open_bos_stream.mediamtx.service import MediaMTXService
from open_bos_stream.recording.library import RecordingLibrary
from open_bos_stream.recording.playback import RecordingPlaybackCache
from open_bos_stream.recording.service import RecordingService
from open_bos_stream.snapshot.library import SnapshotLibrary
from open_bos_stream.snapshot.service import SnapshotService
from open_bos_stream.stream.service import StreamService
from open_bos_stream.stream.fullscreen_relay import FullscreenRelayManager
from open_bos_stream.stream.probe import StreamProbeService
from open_bos_stream.system.health import HealthService
from open_bos_stream.stream_output.manager import (
    StreamOutputManager,
)
from open_bos_stream.media.library import (
    MediaLibrary,
)
from open_bos_stream.media.storage import MediaStorageService
from open_bos_stream.auth.service import AuthService
from open_bos_stream.db.database import Database
from open_bos_stream.incidents.service import IncidentService
from open_bos_stream.org.service import OrgService
from open_bos_stream.auth.guest_links import GuestLinkStore
from open_bos_stream.core.event_log import ServerEventLog
from open_bos_stream.notifications.account_mail import AccountMailService
from open_bos_stream.notifications.service import NotificationService
from open_bos_stream.notifications.push_service import PushService
from open_bos_stream.auth.rate_limit import LoginRateLimiter
from open_bos_stream.stream_output.service import (
    StreamOutputService,
)
from open_bos_stream.system.info import (
    SystemInfoService,
)
from open_bos_stream.system.administration import (
    SystemAdministrationService,
)
from open_bos_stream.weather.radar import RadarService
from open_bos_stream.weather.service import WeatherService

# ---------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------

config = ConfigLoader().load()
# Liest und schreibt stream.yaml für die Konfigurationsseite (api/config.py).
config_loader = ConfigLoader()

# Eine Datenbank für Organisationen, Konten, Einsätze, Checklisten und DJI.
# Migration und Grundanlage einmalig beim Start (main.lifespan).
database = Database(config_path("open-bos.db"))
org_service = OrgService(database)
incident_service = IncidentService(org_service)
auth_service = AuthService(org=org_service, incidents=incident_service)
guest_link_store = GuestLinkStore()
# Alle Dateien neben stream.yaml (core/paths.py; Tests: temporäres Verzeichnis).
server_event_log = ServerEventLog(config_path("event_log.jsonl"))
auth_service.guest_links = guest_link_store
login_rate_limiter = LoginRateLimiter()


# ---------------------------------------------------------
# Infrastruktur
# ---------------------------------------------------------

mediamtx_client = MediaMTXClient()
process_runner = ProcessRunner()

mediamtx_service = MediaMTXService(
    mediamtx_client
)


# ---------------------------------------------------------
# Services
# ---------------------------------------------------------

stream_service = StreamService(
    config=config,
    mediamtx_service=mediamtx_service,
    runner=process_runner,
)

fullscreen_relay_manager = FullscreenRelayManager(
    config=config,
    mediamtx=mediamtx_client,
)

stream_output_manager = StreamOutputManager(
    config
)

stream_probe_service = StreamProbeService(
    config,
    process_runner,
)

config_apply_service = ConfigApplyService(
    loader=ConfigLoader(),
    runtime_config=config,
    stream=stream_service,
    outputs=stream_output_manager,
    preflight=ConfigPreflightValidator(process_runner),
    probe=stream_probe_service,
)

display_manager = DisplayManager(
    config.display,
    process_runner,
)

web_access_manager = WebAccessManager(
    config.web_access,
    process_runner,
)

stream_output_service = StreamOutputService(
    config=config,
    mediamtx=mediamtx_client,
    manager=stream_output_manager,
)

health_service = HealthService(
    config=config,
    stream_service=stream_service,
    mediamtx_service=mediamtx_service,
)

system_info_service = SystemInfoService(process_runner)
system_administration_service = SystemAdministrationService(process_runner)
# ---------------------------------------------------------
# Bibliotheken
# ---------------------------------------------------------

recording_library = RecordingLibrary()

snapshot_library = SnapshotLibrary()

media_library = MediaLibrary(
    recordings=recording_library,
    snapshots=snapshot_library,
)

playback_cache = RecordingPlaybackCache(
    recording_library.directory,
    # Vorab erzeugte Kopien nur, solange der Speicher nicht knapp wird.
    has_capacity=lambda: media_storage_service.level() == "ok",
)

media_storage_service = MediaStorageService(
    config=config,
    recording_library=recording_library,
    snapshot_library=snapshot_library,
    playback_cache=playback_cache,
)

def _incident_recording_sources() -> set[str]:
    # Drohnen mit abgeschalteter Einsatzaufnahme auslassen.
    excluded = {item.id for item in config.sources if not item.incident_recording}
    return incident_service.recording_source_ids() - excluded


recording_service = RecordingService(
    config=config,
    mediamtx=mediamtx_client,
    storage=media_storage_service,
    relays=fullscreen_relay_manager,
    event_log=server_event_log,
    incident_sources=_incident_recording_sources,
    on_recording_saved=playback_cache.schedule,
)

snapshot_service = SnapshotService(
    config,
    mediamtx_client,
    runner=process_runner,
    storage=media_storage_service,
    relays=fullscreen_relay_manager,
)

notification_service = NotificationService(
    config,
    event_log=server_event_log,
)

account_mail_service = AccountMailService(
    auth_service,
    notification_service,
    event_log=server_event_log,
)

# ---------------------------------------------------------
# Karte
# ---------------------------------------------------------

dipul_service = DipulService()
# Luftbild-Cache nur mit Größe > 0; geändert wirkt er nach einem Neustart.
basemap_service = BasemapService(
    aerial_cache=(
        TileDiskCache(
            Path(config.map.aerial_cache_path),
            int(config.map.aerial_cache_gb * 1024 ** 3),
        )
        if config.map.aerial_cache_gb > 0
        else None
    )
)

# ---------------------------------------------------------
# Wetter, Checklisten, DJI
# ---------------------------------------------------------

weather_service = WeatherService()
radar_service = RadarService()

# Eine Instanz: gemeinsame Sperre für alle Anfragen.
checklist_service = ChecklistService(incident_service)

# MQTT-Verbindung startet main.lifespan (nur mit config/dji.yaml).
dji = DjiRuntime(
    config=config,
    config_apply=config_apply_service,
    # Zur Laufzeit gelesen, damit Tests den Einsatzdienst tauschen können.
    incidents=lambda: incident_service,
)

# Einheitliche Dokumente des Landkreises (Checklisten-Modul).
documents_directory = config_path("documents")

push_service = PushService(config, auth_service)

dashboard_service = DashboardService(
    config=config,
    stream_service=stream_service,
    health_service=health_service,
    mediamtx_service=mediamtx_service,
    recording_service=recording_service,
    system_info_service=system_info_service,
    stream_output_service=stream_output_service,
    media_storage_service=media_storage_service,
    stream_probe_service=stream_probe_service,
)
