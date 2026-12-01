"""Geräte, Live-Zustand, Einsatzzuordnung und Aufzeichnung.

Jede Nachricht einer Drohne und ihrer Fernsteuerung wird unverändert
gespeichert. Gehört die Drohne zu einem laufenden Einsatz, bleiben die
Daten mit dem Einsatz erhalten. Ohne Einsatz werden sie nach
``BUFFER_HOURS`` gelöscht; bis dahin lassen sie sich bei einer späteren
Zuordnung nachtragen (ab Alarmzeit).
"""

from __future__ import annotations

import csv
import io
import json
import logging
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, insert, select, update

from open_bos_stream.auth.identity import audit_name, display_name
from open_bos_stream.auth.permissions import (
    MANAGE,
    OPERATE,
    VIEW,
    allowed_orgs,
    anywhere,
    has_server,
    may,
)
from open_bos_stream.db.schema import (
    dji_devices,
    drone_records,
    incident_drones,
    incident_sources,
    incidents,
)
from open_bos_stream.dji.live import QUALITIES, RUNNING, LiveControl
from open_bos_stream.dji.telemetry import extract, model_name, parse_topic
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
    IncidentService,
    iso,
    local_now,
    parse_time,
)


logger = logging.getLogger(__name__)

BUFFER_HOURS = 24
ONLINE_SECONDS = 30
# Spur ohne Einsatz: Nach so langer Pause beginnt ein neuer Flug.
FLIGHT_GAP = timedelta(minutes=5)
PERSON_SECONDS = 300
MAX_PAYLOAD = 256 * 1024
TRACK_LIMIT = 2000
SEEN_INTERVAL = timedelta(seconds=10)
CSV_COLUMNS = (
    "zeit", "seriennummer", "drohne", "breite", "laenge", "hoehe_ueber_start_m",
    "akku_prozent", "abstand_startpunkt_m", "flugzustand",
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(value: datetime) -> str:
    """Einheitlich in UTC, damit Zeitangaben als Text vergleichbar sind."""

    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds")


class DroneService:
    def __init__(self, incident_service: IncidentService, clock=utc_now) -> None:
        self.incidents = incident_service
        self.org = incident_service.org
        self.clock = clock
        self._lock = threading.RLock()
        self._live: dict[str, dict] = {}
        self._persons: dict[int, dict[str, dict]] = {}
        # Laufende Flugspur je Drohne, nur im Speicher.
        self._flights: dict[str, dict] = {}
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
        # Nach dem Start einmal je Drohne geprüft, ob ihr Livebild schon läuft.
        self._live_checked: set[str] = set()

    @property
    def _engine(self):
        return self.org.db.engine

    # -----------------------------------------------------
    # Nachrichten
    # -----------------------------------------------------

    def handle(self, topic: str, payload: bytes | str) -> list[tuple[str, str]]:
        """Eine Broker-Nachricht verarbeiten; Rückgabe sind Antworten."""

        parsed = parse_topic(topic)
        if parsed is None or len(payload) > MAX_PAYLOAD:
            return []
        try:
            text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
            message = json.loads(text)
        except (UnicodeDecodeError, ValueError, RecursionError):
            return []
        if not isinstance(message, dict):
            return []
        serial, channel = parsed
        data = message.get("data")
        data = data if isinstance(data, dict) else {}
        now = self.clock()
        with self._lock:
            self._purge(now)
            replies = self._replies(serial, channel, message)
            if channel == "status":
                self._topology(serial, message, data, now)
                device = self.device(serial)
            else:
                device = self._ensure(serial, message.get("gateway"), now)
            if device is None or device["blocked"]:
                return replies
            values = extract(data) if channel in ("osd", "state") else {}
            if channel == "state" and device["kind"] == "controller":
                self.live.note_capacity(serial, data)
            if channel == "services_reply":
                self._live_answer(message)
            if device["kind"] == "aircraft":
                previous = self._live.get(serial)
                if previous and now - previous["at"] > timedelta(seconds=ONLINE_SECONDS):
                    self.live.offline(serial)
            self._remember(serial, values, now)
            if device["kind"] == "aircraft":
                self._trace(serial, values, now)
            incident_id = self._incident_for(device)
            if incident_id is None and channel == "osd" and device["kind"] == "aircraft":
                incident_id = self._auto_assign(device)
            self._record(incident_id, serial, topic, text, values, now)
            if channel == "osd":
                replies = replies + self._supervise(device, now)
        return replies

    def _replies(self, serial: str, channel: str, message: dict) -> list[tuple[str, str]]:
        envelope = {
            key: message.get(key) for key in ("tid", "bid", "method") if message.get(key) is not None
        } | {"timestamp": int(self.clock().timestamp() * 1000)}
        if channel == "status":
            return [(f"sys/product/{serial}/status_reply", json.dumps(envelope | {"data": {"result": 0}}))]
        if channel == "events" and message.get("need_reply") == 1:
            return [(f"thing/product/{serial}/events_reply", json.dumps(envelope | {"data": {"result": 0}}))]
        return []

    def _topology(self, serial: str, message: dict, data: dict, now: datetime) -> None:
        if message.get("method") != "update_topo":
            return
        self._upsert(serial, "controller", data, None, now)
        children = data.get("sub_devices")
        present = set()
        for child in children if isinstance(children, list) else []:
            if not isinstance(child, dict):
                continue
            parsed = parse_topic(f"thing/product/{child.get('sn')}/osd")
            if parsed is None or child.get("sn") is None:
                continue
            present.add(parsed[0])
            self._upsert(parsed[0], "aircraft", child, serial, now)
        # Abgemeldete Drohnen dieser Fernsteuerung sofort als offline führen.
        for device in self._all_devices():
            if device["gateway_serial"] == serial and device["serial"] not in present:
                self._live.pop(device["serial"], None)
                self.live.offline(device["serial"])

    def _upsert(self, serial: str, kind: str, data: dict, gateway: str | None, now: datetime) -> None:
        values = {"kind": kind, "last_seen": stamp(now)}
        if isinstance(data.get("type"), int):
            values["model_type"] = data["type"]
            values["model_sub_type"] = data.get("sub_type") if isinstance(data.get("sub_type"), int) else 0
        if gateway:
            values["gateway_serial"] = gateway
        with self._engine.begin() as connection:
            exists = connection.execute(
                select(dji_devices.c.serial).where(dji_devices.c.serial == serial)
            ).first()
            if exists:
                connection.execute(update(dji_devices).where(dji_devices.c.serial == serial).values(**values))
            else:
                connection.execute(insert(dji_devices).values(serial=serial, first_seen=stamp(now), **values))

    def _ensure(self, serial: str, gateway, now: datetime) -> dict | None:
        gateway = gateway if isinstance(gateway, str) and gateway != serial else None
        device = self.device(serial)
        if device is None:
            kind = "aircraft" if gateway else "controller"
            self._upsert(serial, kind, {}, gateway[:64] if gateway else None, now)
        elif now - self._seen.get(serial, datetime.min.replace(tzinfo=timezone.utc)) >= SEEN_INTERVAL:
            self._upsert(serial, device["kind"], {}, gateway[:64] if gateway else None, now)
            self._seen[serial] = now
        else:
            return device
        return self.device(serial)

    def _remember(self, serial: str, values: dict, now: datetime) -> None:
        entry = self._live.get(serial)
        if entry is None or now - entry["at"] > timedelta(seconds=ONLINE_SECONDS):
            entry = self._live[serial] = {"values": {}, "at": now}
        entry["values"].update(values)
        entry["at"] = now

    def _trace(self, serial: str, values: dict, now: datetime) -> None:
        if "latitude" not in values or "longitude" not in values:
            return
        millis = int(now.timestamp() * 1000)
        flight = self._flights.get(serial)
        if flight is None or now - flight["at"] > FLIGHT_GAP:
            flight = self._flights[serial] = {"started": millis, "at": now, "points": []}
        flight["at"] = now
        points = flight["points"]
        position = (values["longitude"], values["latitude"])
        if points and points[-1][1:] == position:
            return
        # Streng steigend: Die Karte fragt nur nach neueren Punkten.
        points.append((max(millis, points[-1][0] + 1) if points else millis, *position))
        if len(points) > TRACK_LIMIT:
            # Älteres ausdünnen, das letzte Stück bleibt genau.
            recent = TRACK_LIMIT // 4
            points[:-recent] = points[:-recent:2]

    def flight(self, serial: str, after: int = 0) -> dict:
        """Spur des laufenden Flugs ab ``after`` (Millisekunden)."""

        with self._lock:
            flight = self._flights.get(serial)
            if flight is None:
                return {"flight": 0, "track": [], "last": after}
            points = [point for point in flight["points"] if point[0] > after]
            return {
                "flight": flight["started"],
                "track": [[lon, lat] for _, lon, lat in points],
                "last": points[-1][0] if points else after,
            }

    def _record(self, incident_id, serial, topic, text, values, now) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                insert(drone_records).values(
                    incident_id=incident_id,
                    serial=serial,
                    received_at=stamp(now),
                    topic=topic[:160],
                    latitude=values.get("latitude"),
                    longitude=values.get("longitude"),
                    elevation=values.get("elevation"),
                    battery=values.get("battery"),
                    home_distance=values.get("home_distance"),
                    payload=text,
                )
            )

    def _purge(self, now: datetime) -> None:
        if self._purged and now - self._purged < timedelta(hours=1):
            return
        self._purged = now
        with self._engine.begin() as connection:
            connection.execute(
                delete(drone_records).where(
                    drone_records.c.incident_id.is_(None),
                    drone_records.c.received_at < stamp(now - timedelta(hours=BUFFER_HOURS)),
                )
            )

    def purge(self) -> None:
        with self._lock:
            self._purge(self.clock())

    # -----------------------------------------------------
    # Zuordnung zum Einsatz
    # -----------------------------------------------------

    def _active(self, connection, serials: list[str] | None = None) -> list:
        query = (
            select(incident_drones)
            .join(incidents, incidents.c.id == incident_drones.c.incident_id)
            .where(incident_drones.c.removed_at.is_(None), incidents.c.status == "running")
            .order_by(incident_drones.c.id)
        )
        if serials is not None:
            query = query.where(incident_drones.c.serial.in_(serials))
        return connection.execute(query).all()

    def _incident_for(self, device: dict) -> int | None:
        """Laufender Einsatz der Drohne bzw. der Drohne dieser Fernsteuerung."""

        with self._engine.connect() as connection:
            serials = [device["serial"]]
            if device["kind"] == "controller":
                serials = [
                    row.serial for row in connection.execute(
                        select(dji_devices.c.serial).where(dji_devices.c.gateway_serial == device["serial"])
                    )
                ]
            rows = self._active(connection, serials)
        return rows[-1].incident_id if rows else None

    def _auto_assign(self, device: dict) -> int | None:
        """Nur eindeutig: genau ein laufender Einsatz der Wehr."""

        organization_id = device["organization_id"]
        if not organization_id:
            return None
        running = [
            item for item in self.incidents.list(status="running")
            if organization_id in item["organization_ids"]
        ]
        if len(running) != 1:
            return None
        incident = running[0]
        with self._engine.connect() as connection:
            # Von Hand herausgenommene Drohnen nicht erneut zuordnen.
            earlier = connection.execute(
                select(incident_drones.c.id).where(
                    incident_drones.c.incident_id == incident["id"],
                    incident_drones.c.serial == device["serial"],
                )
            ).first()
        if earlier:
            return None
        self._add(incident, device, "System")
        return incident["id"]

    def _add(self, incident: dict, device: dict, actor: str) -> None:
        serials = [device["serial"]] + ([device["gateway_serial"]] if device["gateway_serial"] else [])
        name = device["name"] or device["model"]
        since = stamp(parse_time(incident["alarm_at"]))
        with self._engine.begin() as connection:
            removed = connection.execute(
                select(func.max(incident_drones.c.removed_at)).where(
                    incident_drones.c.incident_id == incident["id"],
                    incident_drones.c.serial == device["serial"],
                )
            ).scalar_one()
            if removed:
                since = max(since, stamp(parse_time(removed)))
            connection.execute(
                insert(incident_drones).values(
                    incident_id=incident["id"],
                    serial=device["serial"],
                    name=name,
                    added_at=iso(local_now()),
                )
            )
            # Schon empfangene Daten dieses Einsatzes nachtragen.
            connection.execute(
                update(drone_records)
                .where(
                    drone_records.c.incident_id.is_(None),
                    drone_records.c.serial.in_(serials),
                    drone_records.c.received_at >= since,
                )
                .values(incident_id=incident["id"])
            )
        self.incidents.record(
            incident["id"], f"Drohnendaten von „{name}“ werden aufgezeichnet",
            actor=actor, kind="source",
        )
        self._add_source(incident["id"], device)

    def _add_source(self, incident_id: int, device: dict) -> None:
        """Verknüpftes Livebild dem Einsatz zuordnen (damit läuft die Aufnahme)."""

        source = self.source_lookup(device["source_id"]) if device["source_id"] else None
        if source is None or source.id in self.incidents.active_source_ids(incident_id):
            return
        with self._engine.begin() as connection:
            connection.execute(insert(incident_sources).values(
                incident_id=incident_id, source_id=source.id,
                source_name=source.name, added_at=iso(local_now()),
            ))
        self.incidents.record(incident_id, f"Livebild „{source.name}“ im Einsatz", kind="source")

    def assign(self, user: dict, incident_id: int, serial: str) -> None:
        incident = self.incidents.require(user, incident_id, edit=True)
        if incident["status"] != "running":
            raise IncidentError("Drohnen lassen sich nur laufenden Einsätzen zuordnen.")
        device = self.device(serial)
        if device is None or device["kind"] != "aircraft" or not self.can_see(user, device):
            raise LookupError("Drohne nicht gefunden.")
        if device["blocked"]:
            raise IncidentError("Diese Drohne ist gesperrt.")
        if not device["organization_id"]:
            raise IncidentError("Bitte die Drohne zuerst einer Wehr zuordnen.")
        if not may(user, "drones", OPERATE, device["organization_id"]):
            raise IncidentAccessError("Zuordnen darf das Drohnenteam der Wehr dieser Drohne.")
        with self._lock:
            with self._engine.connect() as connection:
                if self._active(connection, [serial]):
                    raise IncidentError("Diese Drohne ist bereits in einem laufenden Einsatz.")
            self._add(incident, device, display_name(user))

    def can_release(self, user: dict, incident: dict, serial: str) -> bool:
        device = self.device(serial)
        return self.incidents.can_remove_unit(
            user, incident, device["organization_id"] if device else None
        )

    def release(self, user: dict, incident_id: int, serial: str) -> None:
        incident = self.incidents.require(user, incident_id, edit=True)
        if not self.can_release(user, incident, serial):
            raise IncidentAccessError(
                "Drohnen anderer Wehren nimmt nur die führende Wehr aus dem Einsatz."
            )
        with self._lock:
            with self._engine.begin() as connection:
                row = connection.execute(
                    select(incident_drones).where(
                        incident_drones.c.incident_id == incident_id,
                        incident_drones.c.serial == serial,
                        incident_drones.c.removed_at.is_(None),
                    )
                ).first()
                if row is None:
                    raise LookupError("Drohne ist diesem Einsatz nicht zugeordnet.")
                connection.execute(
                    update(incident_drones)
                    .where(incident_drones.c.id == row.id)
                    .values(removed_at=iso(local_now()))
                )
                device = connection.execute(
                    select(dji_devices.c.source_id).where(dji_devices.c.serial == serial)
                ).first()
                if device and device.source_id:
                    connection.execute(
                        update(incident_sources)
                        .where(
                            incident_sources.c.incident_id == incident_id,
                            incident_sources.c.source_id == device.source_id,
                            incident_sources.c.removed_at.is_(None),
                        )
                        .values(removed_at=iso(local_now()))
                    )
        self.incidents.record(
            incident_id, f"Aufzeichnung der Drohnendaten von „{row.name}“ beendet",
            actor=display_name(user), kind="source",
        )

    # -----------------------------------------------------
    # Geräte
    # -----------------------------------------------------

    @staticmethod
    def _decorate(row) -> dict:
        item = dict(row._mapping)
        item["model"] = model_name(item["model_type"], item["model_sub_type"])
        return item

    def _all_devices(self) -> list[dict]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(dji_devices).order_by(dji_devices.c.kind, dji_devices.c.name, dji_devices.c.serial)
            ).all()
        return [self._decorate(row) for row in rows]

    def device(self, serial: str) -> dict | None:
        with self._engine.connect() as connection:
            row = connection.execute(select(dji_devices).where(dji_devices.c.serial == serial)).first()
        return self._decorate(row) if row else None

    @staticmethod
    def can_see(user: dict | None, device: dict) -> bool:
        if device["organization_id"] is None:
            # Neue Geräte übernimmt ein Admin in seine Wehr.
            return anywhere(user, "drones", MANAGE)
        return may(user, "drones", VIEW, device["organization_id"])

    @staticmethod
    def can_manage(user: dict, device: dict) -> bool:
        if device["organization_id"] is None:
            return anywhere(user, "drones", MANAGE)
        return may(user, "drones", MANAGE, device["organization_id"])

    def _state(self, serial: str, now: datetime) -> dict:
        entry = self._live.get(serial)
        if entry is None or now - entry["at"] > timedelta(seconds=ONLINE_SECONDS):
            return {"online": False}
        return dict(entry["values"]) | {"online": True, "updated_at": stamp(entry["at"])}

    def devices(self, user: dict) -> list[dict]:
        now = self.clock()
        with self._lock:
            return [
                device | {
                    "state": self._state(device["serial"], now),
                    "can_manage": self.can_manage(user, device),
                    "can_operate": self.can_operate(user, device),
                    "live": self.live.view(device["serial"], now),
                    "lenses": self.live.lenses(device) if device["kind"] == "aircraft" else [],
                }
                for device in self._all_devices() if self.can_see(user, device)
            ]

    def update_device(self, user: dict, serial: str, **changes) -> None:
        device = self.device(serial)
        if device is None or not self.can_see(user, device):
            raise LookupError("Gerät nicht gefunden.")
        if not self.can_manage(user, device):
            raise IncidentAccessError("Geräte verwalten Admins der Wehr.")
        values = {}
        if changes.get("name") is not None:
            values["name"] = " ".join(str(changes["name"]).split())[:80]
        if "organization_id" in changes:
            organization_id = changes["organization_id"]
            if organization_id is not None:
                organization = self.org.organization(organization_id)
                if organization is None or organization["archived"]:
                    raise IncidentError("Wehr nicht gefunden.")
            # Ohne Wehr (organization_id None) braucht es Server-Einstellungen.
            if not may(user, "drones", MANAGE, organization_id):
                raise IncidentAccessError("Zuordnen geht nur zu selbst verwalteten Wehren.")
            values["organization_id"] = organization_id
            if organization_id is None:
                values["autostart"] = False
        if changes.get("blocked") is not None:
            values["blocked"] = bool(changes["blocked"])
        if not values:
            return
        with self._lock:
            with self._engine.begin() as connection:
                connection.execute(update(dji_devices).where(dji_devices.c.serial == serial).values(**values))
            if values.get("blocked"):
                self._live.pop(serial, None)
            moved = values.get("organization_id", device["organization_id"]) != device["organization_id"]
            if values.get("blocked") or moved:
                # Eine neue Wehr sieht keine frühere Spur.
                self._flights.pop(serial, None)
        self.org.audit(
            audit_name(user), "DJI-Gerät geändert",
            f"{values.get('name') or device['name'] or device['model']} ({serial})",
            values.get("organization_id", device["organization_id"]),
        )

    def delete_device(self, user: dict, serial: str) -> None:
        """Gerät vergessen; Aufzeichnungen der Einsätze bleiben erhalten."""

        device = self.device(serial)
        if device is None or not self.can_see(user, device):
            raise LookupError("Gerät nicht gefunden.")
        if not self.can_manage(user, device):
            raise IncidentAccessError("Geräte verwalten Admins der Wehr.")
        with self._lock:
            with self._engine.begin() as connection:
                if self._active(connection, [serial]):
                    raise IncidentError("Die Drohne ist gerade in einem Einsatz.")
                connection.execute(delete(dji_devices).where(dji_devices.c.serial == serial))
            self._live.pop(serial, None)
            self._flights.pop(serial, None)
        self.org.audit(
            audit_name(user), "DJI-Gerät entfernt",
            f"{device['name'] or device['model']} ({serial})", device["organization_id"],
        )

    # -----------------------------------------------------
    # Livebild
    # -----------------------------------------------------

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
            stream = self.live.streams.get(serial)
            if stream is None:
                stream = self._recover_live(target, incident_id, now)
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

    def _recover_live(self, aircraft: dict, incident_id: int | None, now: datetime) -> dict | None:
        """Nach einem Neustart: sendet die Drohne schon, das Livebild übernehmen
        statt es (per Autostart) ein zweites Mal zu starten."""

        serial = aircraft["serial"]
        if serial in self._live_checked or not aircraft["source_id"]:
            return None
        self._live_checked.add(serial)
        source = self.source_lookup(aircraft["source_id"])
        if source is None or not source.enabled:
            return None
        try:
            ready = self.media_ready(source.id)
        except Exception:  # noqa: BLE001 – ohne Videodienst wie bisher
            ready = False
        if not ready:
            return None
        logger.info("Livebild von %s läuft bereits und wird übernommen.", serial)
        return self.live.adopt(aircraft, incident_id=incident_id, now=now)

    # -----------------------------------------------------
    # Konten der Fernsteuerungen
    # -----------------------------------------------------

    def register_controller(self, user: dict, serial: str) -> None:
        """Darf dieses Konto den Broker-Zugang dieser Fernsteuerung erhalten?

        Der Zugang hängt an der Seriennummer, nicht am Benutzer. Ist die
        Fernsteuerung einer Wehr zugeordnet, melden nur deren Drohnenteams
        sie an.
        """

        with self._lock:
            device = self.device(serial)
            if device is None:
                self._upsert(serial, "controller", {}, None, self.clock())
                device = self.device(serial)
            if device["kind"] != "controller":
                raise IncidentError("Diese Seriennummer gehört zu einer Drohne.")
            if device["blocked"]:
                raise IncidentAccessError("Diese Fernsteuerung ist gesperrt.")
            operate = allowed_orgs(user, "drones", OPERATE)
            if device["organization_id"]:
                if not may(user, "drones", OPERATE, device["organization_id"]):
                    raise IncidentAccessError("Diese Fernsteuerung gehört zu einer anderen Wehr.")
            elif operate is not None and not has_server(user) and len(operate) == 1:
                with self._engine.begin() as connection:
                    connection.execute(
                        update(dji_devices).where(dji_devices.c.serial == serial)
                        .values(organization_id=next(iter(operate)))
                    )

    def unit_name(self, serial: str) -> str:
        """Kurzname der Wehr einer Fernsteuerung für Pilot 2 (leer ohne Wehr).

        Pilot 2 zeigt ihn in der Cloud-Verbindung und vor gezeichneten
        Elementen; ein persönlicher Name passte nicht zu einem geteilten Gerät.
        """

        device = self.device(serial)
        if device is None or not device["organization_id"]:
            return ""
        organization = self.org.organization(device["organization_id"])
        if not organization:
            return ""
        # Kurz, weil Pilot 2 wenig Platz hat; ohne Kurznamen der volle Name.
        return organization["short_name"] or organization["name"]

    # -----------------------------------------------------
    # Standorte von Personen (nur im Speicher, ohne Spur)
    # -----------------------------------------------------

    def share_location(self, user: dict, incident_id: int, latitude: float, longitude: float,
                       accuracy: float | None = None, age: float | None = None) -> None:
        """``age``: Sekunden seit der Messung auf dem Gerät."""

        incident = self.incidents.require(user, incident_id)
        if incident["status"] != "running":
            raise IncidentError("Standorte lassen sich nur in laufenden Einsätzen teilen.")
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise IncidentError("Ungültige Koordinate.")
        now = self.clock()
        age = age if age is not None and 0 <= age < 86_400 else 0
        with self._lock:
            self._persons.setdefault(incident_id, {})[user["username"]] = {
                "name": display_name(user),
                "latitude": round(latitude, 6),
                "longitude": round(longitude, 6),
                "accuracy": round(accuracy) if accuracy is not None and 0 <= accuracy < 100_000 else None,
                "at": now,
                "measured": now - timedelta(seconds=age),
            }

    def stop_sharing(self, user: dict, incident_id: int) -> None:
        with self._lock:
            self._persons.get(incident_id, {}).pop(user["username"], None)

    @staticmethod
    def _person(entry: dict, now: datetime) -> dict:
        """Standort mit Alter der Messung in Sekunden."""

        result = {key: value for key, value in entry.items() if key != "measured"}
        return result | {"age": max(0, int((now - entry["measured"]).total_seconds()))}

    def persons(self, incident_id: int) -> list[dict]:
        now = self.clock()
        limit = now - timedelta(seconds=PERSON_SECONDS)
        with self._lock:
            entries = self._persons.get(incident_id, {})
            for key in [key for key, entry in entries.items() if entry["at"] < limit]:
                del entries[key]
            return [self._person(entry, now) | {"at": stamp(entry["at"])} for entry in entries.values()]

    def shared_positions(self, incident_ids: list[int]) -> dict[str, dict]:
        """Jüngster geteilter Standort je Konto in diesen Einsätzen."""

        result: dict[str, dict] = {}
        now = self.clock()
        limit = now - timedelta(seconds=PERSON_SECONDS)
        with self._lock:
            for incident_id in incident_ids:
                for username, entry in self._persons.get(incident_id, {}).items():
                    if entry["at"] >= limit and (
                            username not in result or entry["at"] > result[username]["at"]):
                        result[username] = entry
        return {username: self._person(entry, now) for username, entry in result.items()}

    def active_serials(self, incident_ids: list[int]) -> list[str]:
        """Drohnen, die diesen laufenden Einsätzen gerade zugeordnet sind."""

        with self._engine.connect() as connection:
            rows = self._active(connection)
        return sorted({row.serial for row in rows if row.incident_id in incident_ids})

    def state(self, serial: str) -> dict:
        """Letzte Live-Werte eines Geräts, ``online`` False ohne Daten."""

        with self._lock:
            return self._state(serial, self.clock())

    # -----------------------------------------------------
    # Auswertung
    # -----------------------------------------------------

    def assignments(self, incident_id: int) -> list[dict]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(incident_drones)
                .where(incident_drones.c.incident_id == incident_id)
                .order_by(incident_drones.c.id)
            ).all()
        return [dict(row._mapping) | {"active": row.removed_at is None} for row in rows]

    def deployed(self, incident_id: int) -> list[dict]:
        """Zugeordnete DJI-Drohnen mit Modell, für Einsatzseite und Bericht."""

        result = []
        for entry in self.assignments(incident_id):
            device = self.device(entry["serial"])
            result.append(entry | {
                "name": (device or {}).get("name") or entry["name"],
                "model": (device or {}).get("model", ""),
                "source_id": (device or {}).get("source_id"),
            })
        return result

    def positions(self, incident: dict, *, after: int = 0) -> dict:
        """Drohnen des Einsatzes mit Live-Werten und Flugspur ab ``after``."""

        now = self.clock()
        drones: dict[str, dict] = {}
        for entry in self.assignments(incident["id"]):
            active = entry["active"] and incident["status"] == "running"
            drones[entry["serial"]] = {
                "serial": entry["serial"], "name": entry["name"], "active": active,
                "track": [], "state": {"online": False}, "controller": None,
            }
        last = after
        with self._engine.connect() as connection:
            for serial, drone in drones.items():
                rows = connection.execute(
                    select(drone_records.c.id, drone_records.c.longitude, drone_records.c.latitude)
                    .where(
                        drone_records.c.incident_id == incident["id"],
                        drone_records.c.serial == serial,
                        drone_records.c.latitude.is_not(None),
                        drone_records.c.id > after,
                    )
                    .order_by(drone_records.c.id)
                ).all()
                if not rows:
                    continue
                last = max(last, rows[-1].id)
                step = max(1, -(-len(rows) // TRACK_LIMIT))
                points = rows[::step]
                if points[-1].id != rows[-1].id:
                    points.append(rows[-1])
                drone["track"] = [[row.longitude, row.latitude] for row in points]
        for serial, drone in drones.items():
            if not drone["active"]:
                continue
            device = self.device(serial)
            if device is None:
                continue
            drone["name"] = device["name"] or drone["name"]
            drone["source_id"] = device["source_id"]
            with self._lock:
                drone["state"] = self._state(serial, now)
                if device["gateway_serial"]:
                    state = self._state(device["gateway_serial"], now)
                    # Auch ohne GPS: Der Akkustand der Fernsteuerung zählt.
                    if state["online"]:
                        drone["controller"] = {key: state.get(key) for key in ("latitude", "longitude", "battery")}
        return {"drones": list(drones.values()), "persons": self.persons(incident["id"]), "last": last}

    def summary(self, incident_id: int) -> list[dict]:
        """Kennzahlen je Gerät aus der Aufzeichnung."""

        names = {item["serial"]: item["name"] for item in self.assignments(incident_id)}
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(
                    drone_records.c.serial,
                    func.count().label("records"),
                    func.min(drone_records.c.received_at).label("first"),
                    func.max(drone_records.c.received_at).label("last"),
                    func.max(drone_records.c.elevation).label("max_elevation"),
                    func.max(drone_records.c.home_distance).label("max_home_distance"),
                    func.min(drone_records.c.battery).label("min_battery"),
                )
                .where(drone_records.c.incident_id == incident_id)
                .group_by(drone_records.c.serial)
            ).all()
        result = []
        for row in rows:
            item = dict(row._mapping)
            device = self.device(row.serial)
            item["aircraft"] = row.serial in names
            item["name"] = names.get(row.serial) or (
                (device["name"] or device["model"]) if device else row.serial
            )
            result.append(item)
        return sorted(result, key=lambda item: (not item["aircraft"], item["name"]))

    def _rows(self, incident_id: int) -> Iterator:
        last = 0
        while True:
            with self._engine.connect() as connection:
                rows = connection.execute(
                    select(drone_records)
                    .where(drone_records.c.incident_id == incident_id, drone_records.c.id > last)
                    .order_by(drone_records.c.id)
                    .limit(500)
                ).all()
            if not rows:
                return
            last = rows[-1].id
            yield from rows

    def export_jsonl(self, incident_id: int) -> Iterator[str]:
        """Vollständige Aufzeichnung, eine Nachricht je Zeile."""

        for row in self._rows(incident_id):
            yield json.dumps({
                "received_at": row.received_at,
                "serial": row.serial,
                "topic": row.topic,
                "payload": json.loads(row.payload),
            }, ensure_ascii=False) + "\n"

    def export_csv(self, incident_id: int) -> Iterator[str]:
        """Flugwerte der Drohnen als Tabelle (Semikolon, für Excel)."""

        names = {item["serial"]: item["name"] for item in self.assignments(incident_id)}

        def line(values) -> str:
            buffer = io.StringIO()
            csv.writer(buffer, delimiter=";").writerow(values)
            return buffer.getvalue()

        def cell(text: str) -> str:
            # Keine Formeln aus Gerätenamen in der Tabellenkalkulation.
            return f"'{text}" if text[:1] in ("=", "+", "-", "@") else text

        yield "﻿" + line(CSV_COLUMNS)
        for row in self._rows(incident_id):
            if row.serial not in names or row.latitude is None:
                continue
            message = json.loads(row.payload)
            yield line((
                parse_time(row.received_at).strftime("%d.%m.%Y %H:%M:%S"),
                cell(row.serial), cell(names[row.serial]), row.latitude, row.longitude,
                row.elevation, row.battery, row.home_distance,
                extract(message.get("data") or {}).get("mode", ""),
            ))
