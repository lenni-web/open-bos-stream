"""
Open BOS Drohnen
Application Entry Point
"""

from contextlib import asynccontextmanager

# Vor allen anderen Modulen: Uhrzeiten in Mails, Dateinamen und Journal in
# deutscher Zeit statt der (oft UTC-)Systemzeit des Servers.
from open_bos_stream.core.timezone import apply_timezone

ACTIVE_TIMEZONE = apply_timezone()

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from open_bos_stream.version import VERSION
from open_bos_stream.core.paths import STATIC_DIR

from open_bos_stream.core import background, container
from open_bos_stream.auth.middleware import AuthMiddleware
from open_bos_stream.api import errors as api_errors
from open_bos_stream.api.auth import router as auth_router
from open_bos_stream.api.input import (
    router as input_router,
)
from open_bos_stream.api.encoder import (
    router as encoder_router,
)
from open_bos_stream.api.video_devices import (
    router as video_devices_router,
)
from open_bos_stream.api.display import (
    router as display_router,
)
from open_bos_stream.api.web_access import (
    router as web_access_router,
)
from open_bos_stream.api.map import (
    online_router as map_online_router,
    router as map_router,
)
from open_bos_stream.api.stream import router as stream_router
from open_bos_stream.api.web import router as web_router
from open_bos_stream.api.system import router as system_router
from open_bos_stream.api.dashboard import router as dashboard_router
from open_bos_stream.api.config import router as config_router
from open_bos_stream.api.pilot import router as pilot_router
from open_bos_stream.api.recording import router as recording_router
from open_bos_stream.api.snapshot import router as snapshot_router
from open_bos_stream.api.media import (
    router as media_router,
)
from open_bos_stream.api.stream_output import (
    router as stream_output_router,
)
from open_bos_stream.api.mediamtx_auth import (
    router as mediamtx_auth_router,
)
from open_bos_stream.api.notifications import (
    router as notifications_router,
)
from open_bos_stream.api.dji import router as dji_router
from open_bos_stream.api.flights import router as flights_router
from open_bos_stream.api.guest import router as guest_router
from open_bos_stream.api.weather import router as weather_router
from open_bos_stream.api.organizations import router as organizations_router
from open_bos_stream.api.push import router as push_router
from open_bos_stream.api.incidents import router as incidents_router
from open_bos_stream.api.checklists import (
    documents_router,
    router as checklists_router,
)
from open_bos_stream.log.logger import setup_logging
import logging

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialisiert die Anwendung."""

    container.server_event_log.record(
        "info",
        f"🚒 Open BOS Drohnen gestartet · Version {VERSION}",
    )

    # Der erste Zugriff auf den Container (oben) baut alle Dienste.
    # Datenbank migrieren, Grundstruktur anlegen, alte Benutzerdatei
    # übernehmen – einmalig hier, bevor die erste Anfrage ankommt; alle
    # Dienste setzen danach eine fertige Datenbank voraus. Bestehende Quellen
    # der Start-Wehr zuordnen (nur beim ersten Start mit 0.21).
    organizations = container.auth_service.ready()
    assigned = container.config_apply_service.assign_unowned_sources(
        organizations.default_organization_id()
    )
    container.guest_link_store.assign_unowned(organizations.default_organization_id())
    if assigned:
        container.server_event_log.record(
            "info",
            "🏢 Drohnen der Start-Organisation zugeordnet: " + ", ".join(assigned),
        )

    setup_code = container.auth_service.ensure_setup_code()
    if setup_code:
        # Nur der Ort, nie der Code selbst: Das Journal lesen oft mehr Personen
        # als den Konfigurationsordner (der Installer zeigt den Code an).
        logger.warning(
            "Ersteinrichtung ausstehend. Der Einrichtungscode steht in %s.",
            container.auth_service.setup_code_file,
        )

    if container.stream_service.managed:
        try:
            if not container.stream_service.running:
                container.stream_service.start()
        except Exception:
            logger.exception(
                "Der interne Streamer konnte nicht gestartet werden."
            )

    # DJI-Anbindung (nur mit config/dji.yaml).
    try:
        container.dji.start()
    except Exception:
        logger.exception("DJI-Anbindung konnte nicht gestartet werden.")

    # Hintergrundaufgaben (Aufnahmen, Speicher, Störungen, Lastverlauf):
    # core/background.py.
    tasks = background.start()
    try:
        yield
    finally:
        await background.stop(tasks)

    container.dji.stop()
    container.server_event_log.record("info", "🚒 Open BOS Drohnen wird beendet")

    # Vor dem Aufnahmeende, damit beim Beenden keine Umwandlung mehr startet.
    container.playback_cache.close()

    if container.recording_service.recording_active:
        try:
            background.note_interrupted_recordings(
                container.recording_service,
                container.incident_service,
                container.config.sources,
            )
        except Exception:
            logger.exception("Unterbrochene Aufnahmen nicht im Einsatzprotokoll vermerkt.")
        try:
            container.recording_service.stop_all()
        except Exception:
            logger.exception(
                "Laufende Aufnahmen konnten nicht sauber beendet werden."
            )

    container.fullscreen_relay_manager.close()

    if container.stream_service.managed:
        try:
            container.stream_service.stop()
        except Exception:
            logger.exception(
                "Der interne Streamer konnte nicht gestoppt werden."
            )


app = FastAPI(
    title="Open BOS Drohnen",
    version=VERSION,
    lifespan=lifespan,
)
app.add_middleware(AuthMiddleware, provider=lambda: container.auth_service)
api_errors.install(app)

# ----------------------------------------------------------
# Static Files
# ----------------------------------------------------------

app.mount(
    "/static",
    StaticFiles(directory=STATIC_DIR),
    name="static",
)

# ----------------------------------------------------------
# Router
# ----------------------------------------------------------

app.include_router(web_router)
app.include_router(auth_router)
app.include_router(stream_router)
app.include_router(input_router)
app.include_router(system_router)
app.include_router(dashboard_router)
app.include_router(config_router)
app.include_router(recording_router)
app.include_router(snapshot_router)
app.include_router(media_router)
app.include_router(stream_output_router)
app.include_router(encoder_router)
app.include_router(video_devices_router)
app.include_router(display_router)
app.include_router(web_access_router)
# Online-Grundkarten vor den allgemeinen Offline-Kartenrouten.
app.include_router(map_online_router)
app.include_router(map_router)
app.include_router(mediamtx_auth_router)
app.include_router(notifications_router)
app.include_router(guest_router)
app.include_router(weather_router)
app.include_router(organizations_router)
app.include_router(push_router)
app.include_router(incidents_router)
app.include_router(checklists_router)
app.include_router(documents_router)
app.include_router(dji_router)
app.include_router(flights_router)
app.include_router(pilot_router)
