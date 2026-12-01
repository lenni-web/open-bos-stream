"""DJI-Anbindung zur Laufzeit: Drohnendienst, MQTT-Verbindung, Empfangsstellen.

Eine Instanz im Container (``core/container.py``). Der Start beim
Anwendungsstart (``main.lifespan``) verbindet den Broker, aber nur mit
eingerichteter ``config/dji.yaml``. ``load_config`` liest diese Datei bei
jedem Aufruf neu; Tests ersetzen es am Objekt.
"""

from __future__ import annotations

import logging
from typing import Callable

from open_bos_stream.dji.config import load_config
from open_bos_stream.dji.mqtt import BrokerClient
from open_bos_stream.dji.receiver import Receivers
from open_bos_stream.dji.service import DroneService
from open_bos_stream.incidents.service import IncidentService

logger = logging.getLogger(__name__)


class DjiRuntime:
    def __init__(
        self,
        *,
        config,
        config_apply,
        incidents: Callable[[], IncidentService],
        media_ready: Callable[[str], bool] = lambda path: False,
    ) -> None:
        self.config = config
        self.media_ready = media_ready
        self.config_apply = config_apply
        # Bei jedem Zugriff gelesen: Tests tauschen den Einsatzdienst aus.
        self._incidents = incidents
        self.load_config = load_config
        self.broker: BrokerClient | None = None
        self._drones: DroneService | None = None

    # -----------------------------------------------------
    # Drohnendienst
    # -----------------------------------------------------

    def drones(self) -> DroneService:
        """Eine Instanz (Flugdaten im Speicher), neu bei anderem Einsatzdienst."""

        incidents = self._incidents()
        if self._drones is None or self._drones.incidents is not incidents:
            service = DroneService(incidents)
            service.source_lookup = lambda source_id: next(
                (item for item in self.config.sources if item.id == source_id), None)
            service.rtmp_host = lambda: self.load_config().public_host
            service.publish = self.publish
            service.media_ready = self.media_ready
            self._drones = service
        return self._drones

    def publish(self, topic: str, payload) -> bool:
        return bool(self.broker and self.broker.publish(topic, payload))

    @property
    def connected(self) -> bool:
        return bool(self.broker and self.broker.connected)

    # -----------------------------------------------------
    # Start und Ende
    # -----------------------------------------------------

    def start(self) -> None:
        """Beim Anwendungsstart: nur mit eingerichteter ``config/dji.yaml``."""

        dji = self.load_config()
        if not dji.enabled:
            return
        self.drones().purge()
        try:
            self.adopt_linked_sources()
        except Exception:
            logger.exception("Verknüpfte Livebilder nicht übernommen.")
        self.broker = BrokerClient(dji, lambda topic, payload: self.drones().handle(topic, payload))
        self.broker.start()

    def stop(self) -> None:
        if self.broker is not None:
            self.broker.stop()
            self.broker = None

    # -----------------------------------------------------
    # Empfangsstellen (Livebild der Drohne als Quelle)
    # -----------------------------------------------------

    def receivers(self) -> Receivers:
        return Receivers(self.config_apply, self.config)

    def adopt_linked_sources(self) -> None:
        """Bis 0.27.1 von Hand verknüpfte Drohnen als Empfangsstelle übernehmen."""

        for device in self.drones()._all_devices():
            source = self.receivers().get(device["source_id"])
            if source is not None and not source.dji_serial:
                self.receivers().save(device)

    def sync_receiver(self, serial: str) -> None:
        """Name und Wehr der Empfangsstelle mit der Drohne führen."""

        device = self.drones().device(serial)
        if device is None or self.receivers().get(device["source_id"]) is None:
            return
        changes = {"name": device["name"] or device["model"], "organization_id": device["organization_id"]}
        if not device["organization_id"]:
            changes["enabled"] = False
        self.receivers().save(device, **changes)

    # -----------------------------------------------------
    # Einsatzkarte
    # -----------------------------------------------------

    def incident_streams(self, incident: dict, user: dict | None = None) -> list[dict]:
        """Livebilder des laufenden Einsatzes für die Einsatzkarte.

        Mit ``user`` kommt zu bedienbaren DJI-Drohnen die Steuerung von Linse
        und Qualität dazu (nicht für Gastlinks).
        """

        if incident["status"] != "running":
            return []
        drones = self.drones()
        active = set(drones.incidents.active_source_ids(incident["id"]))
        controls = {}
        if user is not None:
            controls = {
                item["source_id"]: {
                    "serial": item["serial"], "lenses": item["lenses"],
                    "quality": item["live_quality"],
                    "message": item["live"]["message"],
                }
                for item in drones.devices(user)
                if item["kind"] == "aircraft" and item["source_id"] and item["can_operate"]
            }
        return [
            {"source_id": source.id, "name": source.name, "viewer_path": source.viewer_path}
            | ({"dji": controls[source.id]} if source.id in controls else {})
            for source in self.config.sources if source.enabled and source.id in active
        ]
