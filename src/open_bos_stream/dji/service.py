"""Geräte, Live-Zustand, Einsatzzuordnung und Aufzeichnung.

Jede Nachricht einer Drohne und ihrer Fernsteuerung wird unverändert
gespeichert. Gehört die Drohne zu einem laufenden Einsatz, bleiben die
Daten mit dem Einsatz erhalten. Ohne Einsatz werden sie nach
``BUFFER_HOURS`` gelöscht; bis dahin lassen sie sich bei einer späteren
Zuordnung nachtragen (ab Alarmzeit).

Der Dienst ist in Abschnitte unter ``dji/drones/`` aufgeteilt (Nachrichten,
Zuordnung, Geräte, Livebild, Konten, Standorte, Auswertung, Flugbuch); hier werden sie
zusammengesetzt und der gemeinsame Zustand angelegt.
"""

from __future__ import annotations

import threading
from datetime import datetime

from open_bos_stream.dji.drones.accounts import DroneAccounts
from open_bos_stream.dji.drones.assignment import DroneAssignment
from open_bos_stream.dji.drones.base import (  # noqa: F401 – auch für Aufrufer
    BUFFER_HOURS,
    CSV_COLUMNS,
    FLIGHT_GAP,
    MAX_PAYLOAD,
    ONLINE_SECONDS,
    PERSON_SECONDS,
    SEEN_INTERVAL,
    TRACK_LIMIT,
    stamp,
    utc_now,
)
from open_bos_stream.dji.drones.devices import DroneDevices
from open_bos_stream.dji.drones.flights import DroneFlights
from open_bos_stream.dji.drones.live import DroneLive
from open_bos_stream.dji.drones.locations import DroneLocations
from open_bos_stream.dji.drones.messages import DroneMessages
from open_bos_stream.dji.drones.reports import DroneReports
from open_bos_stream.dji.live import LiveControl
from open_bos_stream.incidents.service import IncidentService


class DroneService(
    DroneMessages,
    DroneAssignment,
    DroneDevices,
    DroneLive,
    DroneAccounts,
    DroneLocations,
    DroneReports,
    DroneFlights,
):
    def __init__(self, incident_service: IncidentService, clock=utc_now) -> None:
        self.incidents = incident_service
        self.org = incident_service.org
        self.clock = clock
        self._lock = threading.RLock()
        self._live: dict[str, dict] = {}
        self._persons: dict[int, dict[str, dict]] = {}
        # Laufende Flugspur je Drohne, nur im Speicher.
        self._flights: dict[str, dict] = {}
        # Flugbuch: Drohnen in der Luft, Akkus (letztes Speichern, Ladestand).
        self._airborne: dict[str, dict] = {}
        self._battery_saved: dict[str, datetime] = {}
        self._battery_percent: dict[str, int] = {}
        # Überflogene Fläche je Einsatz (zwischengespeichert).
        self._coverage: dict[int, dict] = {}
        # Von der Anwendung gesetzt: Meldung zu einem auffälligen Akku.
        self.notify_battery = lambda device, serial, text: None
        self._seen: dict[str, datetime] = {}
        self._purged: datetime | None = None
        self.live = LiveControl()
        # Von der Anwendung gesetzt: Drohne (Quelle) zu einer ID, öffentlicher
        # Servername für RTMP und Versand an den Broker.
        self.source_lookup = lambda source_id: None
        self.rtmp_host = lambda: ""
        self.publish = lambda topic, payload: False
        # Kommt auf diesem MediaMTX-Pfad gerade ein Bild an?
        self.media_ready = lambda path: False
        # Letzter Abgleich des Livebilds je Drohne mit dem Videodienst
        # (Start und Stopp in Pilot 2, Übernahme nach einem Neustart).
        self._live_checked: dict[str, datetime] = {}

    @property
    def _engine(self):
        return self.org.db.engine
