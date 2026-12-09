"""Zuordnung von Drohnen zu Einsätzen (von Hand und automatisch).

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

from sqlalchemy import func, insert, select, update

from open_bos_stream.auth.identity import display_name
from open_bos_stream.auth.permissions import (
    OPERATE,
    may,
)
from open_bos_stream.db.schema import (
    dji_devices,
    drone_records,
    incident_drones,
    incident_sources,
    incidents,
)
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
    iso,
    local_now,
    parse_time,
)

from open_bos_stream.dji.drones.base import (
    stamp,
)

class DroneAssignment:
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

    def controller_incident(self, serial: str) -> int | None:
        """Einsatz, zu dem eine Meldung dieser Fernsteuerung gehört.

        Der Einsatz ihrer Drohne, sonst der einzige laufende Einsatz ihrer
        Wehr (ohne die Drohne dabei zuzuordnen).
        """

        device = self.device(serial)
        if device is None:
            return None
        incident_id = self._incident_for(device)
        if incident_id is not None or not device["organization_id"]:
            return incident_id
        running = [item["id"] for item in self.incidents.list(status="running")
                   if device["organization_id"] in item["organization_ids"]]
        return running[0] if len(running) == 1 else None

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

    def incident_overview(self, user: dict, incident_id: int) -> dict:
        """Drohnen eines Einsatzes mit Zustand und Rechten, dazu zuordenbare.

        Zuordenbar sind freigegebene Drohnen mit Wehr, die das Konto bedienen
        darf und die nicht schon aktiv im Einsatz sind (nur bei laufendem
        Einsatz und Bearbeitungsrecht).
        """

        incident = self.incidents.require(user, incident_id)
        can_edit = self.incidents.can_edit(user, incident)
        running = incident["status"] == "running"
        assignments = self.assignments(incident_id)
        live = {item["serial"]: item for item in self.devices(user)}
        for entry in assignments:
            device = live.get(entry["serial"]) or {}
            entry["state"] = device.get("state") or {"online": False}
            entry["can_release"] = self.can_release(user, incident, entry["serial"])
            entry["source_id"] = device.get("source_id")
            entry["live"] = device.get("live") or {"status": "stopped", "message": ""}
            entry["can_operate"] = bool(device.get("can_operate"))
        available = []
        if can_edit and running:
            active = {entry["serial"] for entry in assignments if entry["active"]}
            available = [
                {"serial": item["serial"], "name": item["name"] or item["model"],
                 "online": item["state"]["online"]}
                for item in live.values()
                if item["kind"] == "aircraft" and not item["blocked"] and item["organization_id"]
                and item["serial"] not in active
                and may(user, "drones", OPERATE, item["organization_id"])
            ]
        return {
            "drones": assignments,
            "summary": self.summary(incident_id),
            "available": available,
            "can_edit": can_edit,
            "running": running,
        }

    def active_serials(self, incident_ids: list[int]) -> list[str]:
        """Drohnen, die diesen laufenden Einsätzen gerade zugeordnet sind."""

        with self._engine.connect() as connection:
            rows = self._active(connection)
        return sorted({row.serial for row in rows if row.incident_id in incident_ids})
