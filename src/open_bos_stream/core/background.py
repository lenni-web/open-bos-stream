"""Hintergrundaufgaben des Servers, unabhängig von geöffneten Browsern.

Jede Schleife fängt ihre Fehler selbst, protokolliert sie und läuft weiter;
nur das Beenden (``CancelledError``) reicht sie durch. ``main.lifespan``
startet alle Schleifen aus ``LOOPS`` mit ``start()`` und beendet sie mit
``stop()``. Neue Hintergrundaufgaben gehören hierher und in ``LOOPS``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import suppress
from datetime import datetime, timedelta

from open_bos_stream.core import container
from open_bos_stream.core.status_events import StatusEventTracker
from open_bos_stream.media.storage import PLAYBACK_CACHE_MAX_AGE_SECONDS
from open_bos_stream.notifications.monitor import NotificationMonitor
from open_bos_stream.system.backup_status import backup_health

logger = logging.getLogger(__name__)


# ----------------------------------------------------------
# Schleifen
# ----------------------------------------------------------


async def automatic_recording_loop() -> None:
    """Steuert automatische Aufnahmen unabhängig vom Browser."""

    while True:
        try:
            await asyncio.to_thread(container.recording_service.maintain)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Automatische Aufnahmesteuerung fehlgeschlagen.")
        await asyncio.sleep(1)


async def storage_protection_loop() -> None:
    """Überwacht den freien Speicher und bereinigt bei Bedarf."""

    while True:
        try:
            available = await asyncio.to_thread(
                container.media_storage_service.enforce
            )
            if not available and container.recording_service.recording_active:
                message = container.media_storage_service.blocked_message()
                logger.warning(
                    "Laufende Aufnahmen werden wegen Speichermangel beendet."
                )
                await asyncio.to_thread(
                    container.recording_service.stop_for_storage,
                    message,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Speicherüberwachung fehlgeschlagen.")
        await asyncio.sleep(30)


async def load_history_loop() -> None:
    """Misst CPU und Arbeitsspeicher für den Verlauf auf der Systemseite."""

    history = container.load_history
    while True:
        try:
            await asyncio.to_thread(history.sample)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Auslastungsverlauf konnte nicht gemessen werden.")
        await asyncio.sleep(history.interval)


# Nachts ist am wenigsten los; die Umwandlung läuft trotzdem mit nice.
PLAYBACK_CATCH_UP_HOUR = 3
PLAYBACK_CATCH_UP_START_DELAY = 120


def seconds_until_hour(hour: int, now: datetime | None = None) -> float:
    """Sekunden bis zur nächsten vollen Stunde ``hour`` (Ortszeit)."""

    now = now or datetime.now()
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def catch_up_playback_copies() -> int:
    """Fehlende Wiedergabekopien der letzten Tage einplanen.

    Nur Aufnahmen, deren Kopie die Speicherbereinigung nicht ohnehin als
    ungenutzt wieder löschen würde; ältere entstehen beim Abspielen.
    """

    scheduled = container.playback_cache.schedule_missing(
        container.recording_library.directory,
        max_age=PLAYBACK_CACHE_MAX_AGE_SECONDS,
    )
    if scheduled:
        logger.info(
            "%s Wiedergabekopien werden im Hintergrund nachgeholt.", scheduled
        )
    return scheduled


async def playback_catch_up_loop() -> None:
    """Holt fehlende Wiedergabekopien nach dem Start und jede Nacht nach."""

    # Nach dem Start haben Livebild und Aufnahmen zunächst Vorrang.
    delay = PLAYBACK_CATCH_UP_START_DELAY
    while True:
        await asyncio.sleep(delay)
        try:
            await asyncio.to_thread(catch_up_playback_copies)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Wiedergabekopien konnten nicht nachgeholt werden.")
        delay = seconds_until_hour(PLAYBACK_CATCH_UP_HOUR)


def report_expired_guest_links(previously_active: set[str]) -> set[str]:
    """Meldet Gastlinks, die seit der letzten Prüfung abgelaufen sind."""

    links = container.guest_link_store.list()
    active = {link.id for link in links if link.active()}
    for link in links:
        if (
            link.id in previously_active
            and link.id not in active
            and link.revoked_at is None
        ):
            container.server_event_log.record(
                "info",
                f"🔗 Gastlink „{link.label}“ abgelaufen",
                organization_id=link.organization_id,
            )
    return active


async def notification_loop() -> None:
    """Erkennt Störungen und meldet sie per E-Mail und Web Push."""

    monitor = NotificationMonitor()
    tracker = StatusEventTracker()
    active_guest_links = await asyncio.to_thread(
        report_expired_guest_links,
        set(),
    )
    # Dienste beim Start kurz hochfahren lassen, damit MediaMTX und Quellen
    # nicht fälschlich als gestört gelten.
    await asyncio.sleep(15)
    while True:
        try:
            status = await asyncio.to_thread(container.dashboard_service.status)
            status = status | {"backup": await asyncio.to_thread(backup_health)}
            for notice in monitor.evaluate(status, time.monotonic()):
                container.notification_service.enqueue(notice)
                container.push_service.enqueue(notice)
            for level, message, organization_id in tracker.evaluate_detailed(status):
                container.server_event_log.record(
                    level,
                    message,
                    organization_id=organization_id,
                )
            active_guest_links = await asyncio.to_thread(
                report_expired_guest_links,
                active_guest_links,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Störungsüberwachung fehlgeschlagen.")
        await asyncio.sleep(5)


FLIGHT_CHECK_SECONDS = 60


async def flight_log_loop() -> None:
    """Beendet Flüge im Flugbuch, deren Drohne nichts mehr sendet."""

    while True:
        try:
            if container.dji.broker is not None:
                await asyncio.to_thread(container.dji.drones().close_stale_flights)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Flugbuch konnte offene Flüge nicht abschließen.")
        await asyncio.sleep(FLIGHT_CHECK_SECONDS)


LOOPS = (
    automatic_recording_loop,
    storage_protection_loop,
    notification_loop,
    load_history_loop,
    playback_catch_up_loop,
    flight_log_loop,
)


def start() -> list[asyncio.Task]:
    """Alle Schleifen als Aufgaben starten (im laufenden Event-Loop)."""

    return [asyncio.create_task(loop(), name=loop.__name__) for loop in LOOPS]


async def stop(tasks: list[asyncio.Task]) -> None:
    """Alle Aufgaben abbrechen und auf ihr Ende warten."""

    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


# ----------------------------------------------------------
# Beim Beenden
# ----------------------------------------------------------


def note_interrupted_recordings(recordings, incidents, sources) -> None:
    """Beim Beenden ins Einsatzprotokoll schreiben, warum eine Aufnahme endet.

    FFmpeg gehört zum Dienst und endet mit ihm; die Datei bis hierher bleibt.
    Automatische Aufnahmen setzt der neu gestartete Dienst in einer neuen
    Datei fort, so erklären sich zwei Dateien im Einsatz.
    """

    names = {source.id: source.name for source in sources}
    for source_id, automatic in recordings.active_recordings():
        name = names.get(source_id, source_id)
        text = (
            f"Aufnahme von „{name}“ durch Neustart des Servers unterbrochen; "
            "sie wird danach in einer neuen Datei fortgesetzt."
            if automatic else
            f"Aufnahme von „{name}“ durch Neustart des Servers beendet; "
            "bei Bedarf neu starten."
        )
        for incident_id in incidents.running_ids_with_source(source_id):
            incidents.record(incident_id, text, kind="source")
