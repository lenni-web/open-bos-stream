"""Nachrichten vom Broker: Geräte, Live-Werte, Flugspur und Aufzeichnung.

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, insert, select, update

from open_bos_stream.db.schema import (
    dji_devices,
    drone_records,
)
from open_bos_stream.dji.telemetry import extract, parse_topic

from open_bos_stream.dji.drones.base import (
    BUFFER_HOURS,
    ONLINE_SECONDS,
    FLIGHT_GAP,
    MAX_PAYLOAD,
    TRACK_LIMIT,
    SEEN_INTERVAL,
    stamp,
)

class DroneMessages:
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
            if channel == "osd" and device["kind"] == "aircraft":
                self._fly(device, values, data, now, incident_id)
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
                    gimbal_pitch=values.get("gimbal_pitch"),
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
