"""Geräte: Liste, Sichtbarkeit, Verwalten und Live-Zustand.

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, select, update

from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.permissions import (
    MANAGE,
    VIEW,
    anywhere,
    may,
)
from open_bos_stream.db.schema import (
    dji_devices,
)
from open_bos_stream.dji.telemetry import model_name
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
)

from open_bos_stream.dji.drones.base import (
    ONLINE_SECONDS,
    stamp,
)

class DroneDevices:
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

    def state(self, serial: str) -> dict:
        """Letzte Live-Werte eines Geräts, ``online`` False ohne Daten."""

        with self._lock:
            return self._state(serial, self.clock())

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
