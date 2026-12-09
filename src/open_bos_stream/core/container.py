"""
Application Container

Alle Dienste der Anwendung, verdrahtet in ``Container``. Gebaut wird beim
ersten Zugriff, im Betrieb also beim Start (``main.lifespan``), nicht schon
beim Import: Erst dann werden Konfiguration gelesen, Datenbank geöffnet und
Dienste angelegt.

Zugriff wie gewohnt über das Modul, z. B. ``container.auth_service``: Was
das Modul selbst nicht hat, liest es aus der aktuellen Instanz (PEP 562).
Router holen Dienste über ``api/deps.py``.

Tests ersetzen Dienste mit ``monkeypatch.setattr(container, "…", …)``. Das
setzt den Namen am Modul und überdeckt damit den Dienst der Instanz;
``undo()`` entfernt die Überdeckung wieder. Dienste, die einen anderen erst
zur Laufzeit nachschlagen, lesen deshalb über das Modul (``_late``) und
sehen solche Ersetzungen ebenfalls.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from open_bos_stream.auth.guest_links import GuestLinkStore
from open_bos_stream.auth.rate_limit import LoginRateLimiter
from open_bos_stream.auth.service import AuthService
from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.core.config import ConfigLoader
from open_bos_stream.core.config_apply import ConfigApplyService
from open_bos_stream.core.config_preflight import ConfigPreflightValidator
from open_bos_stream.core.event_log import ServerEventLog
from open_bos_stream.core.paths import config_path
from open_bos_stream.core.process import ProcessRunner
from open_bos_stream.dashboard.service import DashboardService
from open_bos_stream.db.database import Database
from open_bos_stream.display.manager import DisplayManager
from open_bos_stream.dji.runtime import DjiRuntime
from open_bos_stream.incidents.service import IncidentService
from open_bos_stream.map.basemaps import BasemapService
from open_bos_stream.map.dipul import DipulService
from open_bos_stream.map.tile_cache import TileDiskCache
from open_bos_stream.media.library import MediaLibrary
from open_bos_stream.media.storage import MediaStorageService
from open_bos_stream.mediamtx.client import MediaMTXClient
from open_bos_stream.mediamtx.service import MediaMTXService
from open_bos_stream.notifications.account_mail import AccountMailService
from open_bos_stream.notifications.push_service import PushService
from open_bos_stream.notifications.service import NotificationService
from open_bos_stream.org.service import OrgService
from open_bos_stream.recording.library import RecordingLibrary
from open_bos_stream.recording.playback import RecordingPlaybackCache
from open_bos_stream.recording.service import RecordingService
from open_bos_stream.snapshot.library import SnapshotLibrary
from open_bos_stream.snapshot.service import SnapshotService
from open_bos_stream.stream.fullscreen_relay import FullscreenRelayManager
from open_bos_stream.stream.probe import StreamProbeService
from open_bos_stream.stream.service import StreamService
from open_bos_stream.stream_output.manager import StreamOutputManager
from open_bos_stream.stream_output.service import StreamOutputService
from open_bos_stream.system.administration import SystemAdministrationService
from open_bos_stream.system.health import HealthService
from open_bos_stream.system.info import SystemInfoService
from open_bos_stream.system.load_history import LoadHistory
from open_bos_stream.weather.radar import RadarService
from open_bos_stream.weather.service import WeatherService
from open_bos_stream.web_access.manager import WebAccessManager


def _late(name: str):
    """Dienst zur Laufzeit über das Modul (Ersetzungen in Tests eingeschlossen)."""

    return getattr(sys.modules[__name__], name)


class Container:
    """Alle Dienste, in der Reihenfolge ihrer Abhängigkeiten angelegt."""

    def __init__(self) -> None:
        # -------------------------------------------------
        # Konfiguration, Datenbank, Anmeldung
        # -------------------------------------------------

        self.config = ConfigLoader().load()
        # Liest und schreibt stream.yaml für die Konfigurationsseite (api/config.py).
        self.config_loader = ConfigLoader()

        # Eine Datenbank für Organisationen, Konten, Einsätze, Checklisten und
        # DJI. Migration und Grundanlage einmalig beim Start (main.lifespan).
        self.database = Database(config_path("open-bos.db"))
        self.org_service = OrgService(self.database)
        self.incident_service = IncidentService(self.org_service)
        self.auth_service = AuthService(org=self.org_service, incidents=self.incident_service)
        self.guest_link_store = GuestLinkStore()
        # Alle Dateien neben stream.yaml (core/paths.py; Tests: temporäres Verzeichnis).
        self.server_event_log = ServerEventLog(config_path("event_log.jsonl"))
        self.auth_service.guest_links = self.guest_link_store
        self.login_rate_limiter = LoginRateLimiter()

        # -------------------------------------------------
        # Infrastruktur
        # -------------------------------------------------

        self.mediamtx_client = MediaMTXClient()
        self.process_runner = ProcessRunner()
        self.mediamtx_service = MediaMTXService(self.mediamtx_client)

        # -------------------------------------------------
        # Streaming, Konfiguration anwenden, System
        # -------------------------------------------------

        self.stream_service = StreamService(
            config=self.config,
            mediamtx_service=self.mediamtx_service,
            runner=self.process_runner,
        )
        self.fullscreen_relay_manager = FullscreenRelayManager(
            config=self.config,
            mediamtx=self.mediamtx_client,
        )
        self.stream_output_manager = StreamOutputManager(self.config)
        self.stream_probe_service = StreamProbeService(self.config, self.process_runner)
        self.config_apply_service = ConfigApplyService(
            loader=ConfigLoader(),
            runtime_config=self.config,
            stream=self.stream_service,
            outputs=self.stream_output_manager,
            preflight=ConfigPreflightValidator(self.process_runner),
            probe=self.stream_probe_service,
        )
        self.display_manager = DisplayManager(self.config.display, self.process_runner)
        self.web_access_manager = WebAccessManager(self.config.web_access, self.process_runner)
        self.stream_output_service = StreamOutputService(
            config=self.config,
            mediamtx=self.mediamtx_client,
            manager=self.stream_output_manager,
        )
        self.health_service = HealthService(
            config=self.config,
            stream_service=self.stream_service,
            mediamtx_service=self.mediamtx_service,
        )
        self.system_info_service = SystemInfoService(self.process_runner)
        self.load_history = LoadHistory()
        self.system_administration_service = SystemAdministrationService(self.process_runner)

        # -------------------------------------------------
        # Aufnahmen und Snapshots
        # -------------------------------------------------

        self.recording_library = RecordingLibrary()
        self.snapshot_library = SnapshotLibrary()
        self.media_library = MediaLibrary(
            recordings=self.recording_library,
            snapshots=self.snapshot_library,
        )
        self.playback_cache = RecordingPlaybackCache(
            self.recording_library.directory,
            # Vorab erzeugte Kopien nur, solange der Speicher nicht knapp wird.
            # (Zur Laufzeit gelesen: der Speicherdienst entsteht erst danach.)
            has_capacity=lambda: _late("media_storage_service").level() == "ok",
        )
        self.media_storage_service = MediaStorageService(
            config=self.config,
            recording_library=self.recording_library,
            snapshot_library=self.snapshot_library,
            playback_cache=self.playback_cache,
        )
        self.recording_service = RecordingService(
            config=self.config,
            mediamtx=self.mediamtx_client,
            storage=self.media_storage_service,
            relays=self.fullscreen_relay_manager,
            event_log=self.server_event_log,
            incident_sources=self._incident_recording_sources,
            on_recording_saved=self.playback_cache.schedule,
        )
        self.snapshot_service = SnapshotService(
            self.config,
            self.mediamtx_client,
            runner=self.process_runner,
            storage=self.media_storage_service,
            relays=self.fullscreen_relay_manager,
        )

        # -------------------------------------------------
        # Benachrichtigungen
        # -------------------------------------------------

        self.notification_service = NotificationService(
            self.config,
            event_log=self.server_event_log,
        )
        self.account_mail_service = AccountMailService(
            self.auth_service,
            self.notification_service,
            event_log=self.server_event_log,
        )

        # -------------------------------------------------
        # Karte
        # -------------------------------------------------

        self.dipul_service = DipulService()
        # Luftbild-Cache nur mit Größe > 0; geändert wirkt er nach einem Neustart.
        self.basemap_service = BasemapService(
            aerial_cache=(
                TileDiskCache(
                    Path(self.config.map.aerial_cache_path),
                    int(self.config.map.aerial_cache_gb * 1024 ** 3),
                )
                if self.config.map.aerial_cache_gb > 0
                else None
            )
        )

        # -------------------------------------------------
        # Wetter, Checklisten, DJI
        # -------------------------------------------------

        self.weather_service = WeatherService()
        self.radar_service = RadarService()
        # Eine Instanz: gemeinsame Sperre für alle Anfragen.
        self.checklist_service = ChecklistService(self.incident_service)
        # MQTT-Verbindung startet main.lifespan (nur mit config/dji.yaml).
        self.dji = DjiRuntime(
            config=self.config,
            config_apply=self.config_apply_service,
            # Zur Laufzeit gelesen, damit Tests den Einsatzdienst tauschen können.
            incidents=lambda: _late("incident_service"),
            # Nach einem Neustart: läuft das Livebild einer Drohne schon?
            media_ready=lambda path: bool((self.mediamtx_client.path(path) or {}).get("ready")),
            battery_notice=self._battery_notice,
        )
        # Einheitliche Dokumente des Landkreises (Checklisten-Modul).
        self.documents_directory = config_path("documents")
        self.push_service = PushService(self.config, self.auth_service)

        # -------------------------------------------------
        # Übersicht
        # -------------------------------------------------

        self.dashboard_service = DashboardService(
            config=self.config,
            stream_service=self.stream_service,
            health_service=self.health_service,
            mediamtx_service=self.mediamtx_service,
            recording_service=self.recording_service,
            system_info_service=self.system_info_service,
            stream_output_service=self.stream_output_service,
            media_storage_service=self.media_storage_service,
            stream_probe_service=self.stream_probe_service,
        )

    @staticmethod
    def _battery_notice(device: dict, serial: str, text: str) -> None:
        """Auffälliger Akku: Ereignisprotokoll der Wehr und Push an sie."""

        from open_bos_stream.notifications.monitor import Notice

        name = device["name"] or device["model"]
        _late("server_event_log").record(
            "warning", f"Akku {serial} der Drohne {name}: {text}",
            organization_id=device["organization_id"],
        )
        _late("push_service").enqueue(Notice(
            event="battery_warning",
            subject=f"Akku auffällig: {name}",
            body=f"Akku {serial}: {text}",
            organization_id=device["organization_id"],
            url="/#drones",
        ))

    @staticmethod
    def _incident_recording_sources() -> set[str]:
        # Drohnen mit abgeschalteter Einsatzaufnahme auslassen.
        excluded = {item.id for item in _late("config").sources if not item.incident_recording}
        return _late("incident_service").recording_source_ids() - excluded


# ---------------------------------------------------------
# Aktuelle Instanz
# ---------------------------------------------------------

_current: Container | None = None
_lock = threading.Lock()


def current() -> Container:
    """Die Instanz der Anwendung; beim ersten Aufruf gebaut."""

    global _current
    if _current is None:
        with _lock:
            if _current is None:
                _current = Container()
    return _current


def built() -> bool:
    """Ob die Instanz schon gebaut ist (ohne sie zu bauen)."""

    return _current is not None


def __getattr__(name: str):
    """``container.X``: Dienste der aktuellen Instanz (baut sie beim ersten Mal)."""

    if name.startswith("__"):
        raise AttributeError(name)
    return getattr(current(), name)
