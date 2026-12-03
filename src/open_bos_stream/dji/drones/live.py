"""Livebild der Drohne: verknüpfen, starten, stoppen, Qualität, Autostart.

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import update

from open_bos_stream.auth.identity import audit_name, display_name
from open_bos_stream.auth.permissions import (
    OPERATE,
    anywhere,
    may,
)
from open_bos_stream.db.schema import (
    dji_devices,
)
from open_bos_stream.dji.live import QUALITIES, RUNNING, LiveControl
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
)


logger = logging.getLogger(__name__)

# Abstand der Abgleiche mit dem Videodienst je Drohne.
LIVE_CHECK_SECONDS = 10
# So lange nach einem Befehl des Servers nicht abgleichen: Das Bild kommt
# erst einige Sekunden nach der Antwort an bzw. läuft nach dem Stopp nach.
LIVE_SETTLE_SECONDS = 30


class DroneLive:
    @staticmethod
    def can_operate(user: dict | None, device: dict) -> bool:
        return may(user, "drones", OPERATE, device["organization_id"])

    def _operable(self, user: dict, serial: str) -> dict:
        device = self.device(serial)
        if device is None or device["kind"] != "aircraft" or not self.can_see(user, device):
            raise LookupError("Drohne nicht gefunden.")
        if not self.can_operate(user, device):
            raise IncidentAccessError("Das Livebild bedient das Drohnenteam der Wehr dieser Drohne.")
        return device

    def set_live(self, user: dict, serial: str, **changes) -> None:
        """Livebild verknüpfen (``source_id``) und Autostart schalten."""

        device = self.device(serial)
        if device is None or device["kind"] != "aircraft" or not self.can_see(user, device):
            raise LookupError("Drohne nicht gefunden.")
        values = {}
        source_id = device["source_id"]
        if "source_id" in changes and changes["source_id"] != device["source_id"]:
            if not self.can_manage(user, device):
                raise IncidentAccessError("Das Livebild verknüpfen Admins der Wehr.")
            source_id = changes["source_id"] or None
            if source_id:
                source = self.source_lookup(source_id)
                if source is None or source.type != "rtmp":
                    raise IncidentError("Verknüpfen lassen sich nur Drohnen mit RTMP-Empfang.")
                if not device["organization_id"] or source.organization_id != device["organization_id"]:
                    raise IncidentError("Livebild und DJI-Drohne müssen derselben Wehr gehören.")
                if any(item["source_id"] == source_id and item["serial"] != serial
                       for item in self._all_devices()):
                    raise IncidentError("Dieses Livebild ist bereits mit einer anderen Drohne verknüpft.")
            values["source_id"] = source_id
            if not source_id:
                values["autostart"] = False
        if changes.get("autostart") is not None:
            if not (self.can_operate(user, device) or self.can_manage(user, device)):
                raise IncidentAccessError("Den Autostart schaltet das Drohnenteam der Wehr.")
            if changes["autostart"] and not source_id:
                raise IncidentError("Bitte zuerst ein Livebild verknüpfen.")
            values["autostart"] = bool(changes["autostart"])
        if not values:
            return
        with self._lock:
            with self._engine.begin() as connection:
                connection.execute(update(dji_devices).where(dji_devices.c.serial == serial).values(**values))
            # Einschalten hebt ein früheres Stoppen von Hand auf.
            if values.get("autostart") and serial in self.live.streams:
                self.live.streams[serial]["hold"] = None
            if values.get("source_id"):
                with self._engine.connect() as connection:
                    active = self._active(connection, [serial])
                if active:
                    self._add_source(active[-1].incident_id, self.device(serial))
        self.org.audit(
            audit_name(user), "DJI-Livebild geändert",
            f"{device['name'] or device['model']} ({serial})", device["organization_id"],
        )

    def set_quality(self, user: dict, serial: str, quality: int) -> None:
        """Qualität merken (gilt auch für den nächsten Start) und anwenden."""

        device = self.device(serial)
        if device is None or device["kind"] != "aircraft" or not self.can_see(user, device):
            raise LookupError("Drohne nicht gefunden.")
        if not (self.can_operate(user, device) or self.can_manage(user, device)):
            raise IncidentAccessError("Die Qualität wählt das Drohnenteam der Wehr.")
        if quality not in QUALITIES:
            raise IncidentError("Unbekannte Qualitätsstufe.")
        with self._lock:
            with self._engine.begin() as connection:
                connection.execute(
                    update(dji_devices).where(dji_devices.c.serial == serial).values(live_quality=quality))
            if self.live.view(serial, self.clock())["status"] in RUNNING:
                if not self.publish(*self.live.set_quality(device, quality, self.clock())):
                    raise IncidentError("Der Nachrichtendienst ist nicht erreichbar.")

    def start_live(self, user: dict, serial: str) -> None:
        device = self._operable(user, serial)
        source = self.source_lookup(device["source_id"]) if device["source_id"] else None
        if source is None or not source.enabled:
            raise IncidentError("Bitte zuerst ein aktives Livebild verknüpfen.")
        with self._lock:
            now = self.clock()
            if not self._state(serial, now)["online"]:
                raise IncidentError("Die Drohne sendet gerade nicht.")
            with self._engine.connect() as connection:
                active = self._active(connection, [serial])
            incident_id = active[-1].incident_id if active else None
            command = self.live.start(device, source, self.rtmp_host(), incident_id=incident_id, now=now)
            if not self.publish(*command):
                self.live.streams.pop(serial, None)
                raise IncidentError("Der Nachrichtendienst ist nicht erreichbar.")
        if incident_id:
            self.incidents.record(
                incident_id, f"Livebild von „{device['name'] or device['model']}“ gestartet",
                actor=display_name(user), kind="source",
            )

    def stop_live(self, user: dict, serial: str) -> None:
        device = self._operable(user, serial)
        with self._lock:
            with self._engine.connect() as connection:
                active = self._active(connection, [serial])
            command = self.live.stop(device, now=self.clock(), hold=active[-1].incident_id if active else None)
            if command is None or not self.publish(*command):
                raise IncidentError("Der Nachrichtendienst ist nicht erreichbar.")

    def pilot_live(self, user: dict, controller_serial: str) -> dict:
        """Empfangsadresse für den Start in Pilot 2 (Liveshare-Modul).

        Gilt für die zuletzt gesehene Drohne an dieser Fernsteuerung. Die
        Adresse enthält den Sende-Schlüssel; nur wer das Livebild der Drohne
        bedienen darf, erhält sie. Ohne Adresse erklärt ``message`` warum.
        """

        controller = self.device(controller_serial)
        if controller is None or controller["kind"] != "controller" or controller["blocked"]:
            raise LookupError("Fernsteuerung nicht gefunden.")
        if controller["organization_id"]:
            allowed = may(user, "drones", OPERATE, controller["organization_id"])
        else:
            allowed = anywhere(user, "drones", OPERATE)
        if not allowed:
            raise IncidentAccessError("Das Livebild bedient das Drohnenteam der Wehr.")
        aircraft = sorted(
            (item for item in self._all_devices()
             if item["kind"] == "aircraft" and item["gateway_serial"] == controller_serial
             and not item["blocked"]),
            key=lambda item: item["last_seen"] or "",
        )
        if not aircraft:
            return {"url": None, "drone": "", "message": "Noch keine Drohne an dieser Fernsteuerung."}
        device = aircraft[-1]
        name = device["name"] or device["model"] or device["serial"]
        answer = {"url": None, "drone": name}
        if not device["source_id"]:
            return answer | {"message": f"Für „{name}“ ist das Livebild nicht eingeschaltet."}
        if not self.can_operate(user, device):
            return answer | {"message": "Das Livebild dieser Drohne bedient das Drohnenteam ihrer Wehr."}
        source = self.source_lookup(device["source_id"])
        if source is None or not source.enabled:
            return answer | {"message": f"Das Livebild von „{name}“ ist abgeschaltet."}
        try:
            url = LiveControl.rtmp_url(self.rtmp_host(), source)
        except IncidentError as exc:
            return answer | {"message": str(exc)}
        return answer | {"url": url, "message": ""}

    def _live_answer(self, message: dict) -> None:
        answered = self.live.reply(message)
        if not answered:
            return
        serial, stream = answered
        if stream["status"] == "error" and stream["incident_id"]:
            device = self.device(serial)
            self.incidents.record(
                stream["incident_id"],
                f"Livebild von „{device['name'] or device['model']}“ nicht gestartet: {stream['message']}",
                kind="source",
            )

    def _supervise(self, device: dict, now: datetime) -> list[tuple[str, str]]:
        """Autostart im Einsatz und Stoppen nach dem Herausnehmen."""

        if device["kind"] == "controller":
            targets = [
                item for item in self._all_devices()
                if item["gateway_serial"] == device["serial"] and item["kind"] == "aircraft"
            ]
        else:
            targets = [self.device(device["serial"])]
        commands = []
        for target in targets:
            serial = target["serial"]
            with self._engine.connect() as connection:
                active = self._active(connection, [serial])
            incident_id = active[-1].incident_id if active else None
            stream = self._sync_live(target, incident_id, now)
            if stream and stream["status"] in RUNNING and stream["incident_id"] not in (None, incident_id):
                command = self.live.stop(target, now=now)
                if command:
                    commands.append(command)
                continue
            if not (device["kind"] == "aircraft" and target["autostart"] and incident_id):
                continue
            source = self.source_lookup(target["source_id"]) if target["source_id"] else None
            if source is None or not source.enabled:
                continue
            if not self.live.wants_autostart(serial, incident_id, now):
                continue
            try:
                commands.append(self.live.start(
                    target, source, self.rtmp_host(), incident_id=incident_id, now=now))
            except IncidentError as exc:
                logger.info("Autostart des Livebilds von %s: %s", serial, exc)
        return commands

    def _sync_live(self, aircraft: dict, incident_id: int | None, now: datetime) -> dict | None:
        """Stand des Livebilds mit dem Videodienst abgleichen.

        Erkennt Start und Stopp in Pilot 2 (am Server vorbei) und übernimmt
        nach einem Neustart ein schon laufendes Bild, statt es (per Autostart)
        ein zweites Mal zu starten.
        """

        serial = aircraft["serial"]
        stream = self.live.streams.get(serial)
        if not aircraft["source_id"] or (stream and stream["status"] == "starting"):
            return stream
        if stream and now - stream["at"] < timedelta(seconds=LIVE_SETTLE_SECONDS):
            return stream
        checked = self._live_checked.get(serial)
        if checked and now - checked < timedelta(seconds=LIVE_CHECK_SECONDS):
            return stream
        self._live_checked[serial] = now
        source = self.source_lookup(aircraft["source_id"])
        if source is None or not source.enabled:
            return stream
        try:
            ready = self.media_ready(source.id)
        except Exception:  # noqa: BLE001 – ohne Videodienst nichts ändern
            return stream
        name = aircraft["name"] or aircraft["model"]
        if ready and (stream is None or stream["status"] not in RUNNING):
            if stream is None:
                logger.info("Livebild von %s läuft bereits und wird übernommen.", serial)
                return self.live.adopt(aircraft, incident_id=incident_id, now=now)
            logger.info("Livebild von %s wurde an der Fernsteuerung gestartet.", serial)
            stream = self.live.adopt(aircraft, incident_id=incident_id, now=now)
            if stream and incident_id:
                self.incidents.record(
                    incident_id, f"Livebild von „{name}“ an der Fernsteuerung gestartet", kind="source")
            return stream
        if not ready and stream and stream["status"] == "live":
            logger.info("Livebild von %s wurde an der Fernsteuerung beendet.", serial)
            # Der Autostart startet es in diesem Einsatz nicht wieder.
            stream.update(status="stopped", at=now, hold=incident_id, message="An der Fernsteuerung beendet.")
            if stream["incident_id"]:
                self.incidents.record(
                    stream["incident_id"], f"Livebild von „{name}“ an der Fernsteuerung beendet",
                    kind="source")
        return stream
