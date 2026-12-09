"""DJI-Anbindung zur Laufzeit: Drohnendienst, MQTT-Verbindung, Empfangsstellen.

Eine Instanz im Container (``core/container.py``). Der Start beim
Anwendungsstart (``main.lifespan``) verbindet den Broker, aber nur mit
eingerichteter ``config/dji.yaml``. ``load_config`` liest diese Datei bei
jedem Aufruf neu; Tests ersetzen es am Objekt.
"""

from __future__ import annotations

import logging
from typing import Callable

from open_bos_stream.auth.permissions import MANAGE, allowed_orgs
from open_bos_stream.core.config_apply import ConfigApplyError
from open_bos_stream.core.models import SOURCE_PROFILE_IDS
from open_bos_stream.dji import accounts
from open_bos_stream.dji.config import load_config
from open_bos_stream.dji.mqtt import BrokerClient
from open_bos_stream.dji.receiver import Receivers
from open_bos_stream.dji.service import DroneService
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
    IncidentService,
)

logger = logging.getLogger(__name__)


class DjiRuntime:
    def __init__(
        self,
        *,
        config,
        config_apply,
        incidents: Callable[[], IncidentService],
        media_ready: Callable[[str], bool] = lambda path: False,
        battery_notice: Callable[[dict, str, str], None] = lambda device, serial, text: None,
    ) -> None:
        self.config = config
        # Auffälliger Akku: Gerät, Seriennummer des Akkus, Hinweistext.
        self.battery_notice = battery_notice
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
            service.notify_battery = lambda device, serial, text: self.battery_notice(device, serial, text)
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
        self.drones().close_interrupted_flights()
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

    def drop_account(self, serial: str) -> None:
        """Broker-Konto einer gesperrten oder entfernten Fernsteuerung löschen."""

        if getattr(self.load_config(), "device_accounts", False) and accounts.SERIAL.match(serial):
            try:
                accounts.remove(serial)
            except accounts.AccountError:
                pass  # Bereits protokolliert; die Anwendung ignoriert das Gerät.

    # -----------------------------------------------------
    # Geräteübersicht und Livebild-Einstellungen
    # -----------------------------------------------------

    def profiles(self) -> list[str]:
        """Empfangsprofile, die für Drohnen-Livebilder freigegeben sind."""

        return [item for item in SOURCE_PROFILE_IDS if item not in self.config.hidden_source_profiles]

    def receiver_view(self, device: dict) -> dict:
        """Livebild-Einstellungen der Drohne, ohne Adresse und Schlüssel."""

        source = self.receivers().get(device.get("source_id"))
        quality = device.get("live_quality") or 0
        if source is None:
            return {"enabled": False, "profile": "direct", "record": True, "quality": quality}
        return {"enabled": source.enabled, "profile": source.profile,
                "record": source.incident_recording, "quality": quality}

    def device_overview(self, user: dict) -> dict:
        """Geräte für die Drohnenseite, mit Wehren und freigegebenen Profilen."""

        service = self.drones()
        organizations = service.incidents.all_organizations()
        managed = allowed_orgs(user, "drones", MANAGE)
        devices = service.devices(user)
        totals = service.drone_flight_totals(
            [item["serial"] for item in devices if item["kind"] == "aircraft"])
        return {
            "devices": [
                item | {"receiver": self.receiver_view(item),
                        "flights": totals.get(item["serial"], {"flights": 0, "seconds": 0, "last": ""})}
                for item in devices
            ],
            "organizations": [
                {"id": item["id"], "name": item["short_name"] or item["name"]}
                for item in organizations if managed is None or item["id"] in managed
            ],
            "organization_names": {
                item["id"]: item["short_name"] or item["name"] for item in organizations
            },
            "profiles": self.profiles(),
            "configured": self.load_config().licensed,
            "broker_connected": self.connected,
        }

    def apply_live_settings(self, user: dict, serial: str, changes: dict) -> None:
        """Livebild einer Drohne einrichten, ein- oder ausschalten.

        Empfangsstelle (Profil, an/aus, Aufnahme im Einsatz) richten nur
        Admins der Wehr ein, und nur bei zugeordneter Wehr. Autostart und
        Qualität darf auch setzen, wer die Drohne bedient (prüft der
        Drohnendienst). Ausschalten beendet ein laufendes Livebild und den
        Autostart, auch ohne erreichbare Fernsteuerung.
        """

        service = self.drones()
        device = service.device(serial)
        if device is None or device["kind"] != "aircraft" or not service.can_see(user, device):
            raise LookupError("Drohne nicht gefunden.")
        changes = dict(changes)
        autostart = changes.pop("autostart", None)
        quality = changes.pop("quality", None)
        settings = {key: value for key, value in changes.items() if value is not None}
        if settings:
            if not service.can_manage(user, device):
                raise IncidentAccessError("Das Livebild richten Admins der Wehr ein.")
            if not device["organization_id"]:
                raise IncidentError("Bitte die Drohne zuerst einer Wehr zuordnen.")
            values = {}
            profile = settings.get("profile")
            if profile:
                if profile not in self.profiles():
                    raise IncidentError("Dieses Empfangsprofil ist nicht freigegeben.")
                values["profile"] = profile
            if "enabled" in settings:
                values["enabled"] = settings["enabled"]
            if "record" in settings:
                values["incident_recording"] = settings["record"]
            if self.receivers().get(device["source_id"]) is None and not settings.get("enabled"):
                raise IncidentError("Bitte zuerst das Livebild einschalten.")
            if settings.get("enabled") is False:
                if service.live.view(serial, service.clock())["status"] in ("starting", "live"):
                    try:
                        service.stop_live(user, serial)
                    except (IncidentError, IncidentAccessError):
                        pass  # Ausschalten gelingt auch ohne erreichbare Fernsteuerung.
                service.set_live(user, serial, autostart=False)
            try:
                source_id = self.receivers().save(device, **values)
            except (ConfigApplyError, ValueError) as exc:
                raise IncidentError(f"Livebild nicht eingerichtet: {exc}") from exc
            service.set_live(user, serial, source_id=source_id)
        if autostart is not None:
            service.set_live(user, serial, autostart=autostart)
        if quality is not None:
            service.set_quality(user, serial, quality)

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
