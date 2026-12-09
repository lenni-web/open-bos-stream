"""Auswertung: Drohnen im Einsatz, Positionen, Kennzahlen und Export.

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator

from sqlalchemy import func, select

from open_bos_stream.db.schema import (
    drone_records,
    incident_drones,
)
from open_bos_stream.dji import coverage as coverage_rules
from open_bos_stream.dji.telemetry import extract
from open_bos_stream.incidents.service import (
    parse_time,
)

from open_bos_stream.dji.drones.base import (
    TRACK_LIMIT,
    CSV_COLUMNS,
)

# Überflogene Fläche höchstens so oft neu berechnen (Sekunden).
COVERAGE_SECONDS = 20

class DroneReports:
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

    # -----------------------------------------------------
    # Überflogene Fläche
    # -----------------------------------------------------

    def coverage(self, incident: dict, items: list[dict]) -> dict:
        """Überflogene Streifen und Anteil je Quadrant (geschätzt).

        Zwischengespeichert, bis neue Flugdaten oder Quadranten dazukommen,
        höchstens alle ``COVERAGE_SECONDS`` neu gerechnet.
        """

        incident_id = incident["id"]
        aircraft = {entry["serial"] for entry in self.assignments(incident_id)}
        with self._engine.connect() as connection:
            last = connection.execute(
                select(func.max(drone_records.c.id)).where(drone_records.c.incident_id == incident_id)
            ).scalar_one() or 0
        shape = tuple((item["id"], json.dumps(item["geometry"])) for item in items)
        key = (last, hash(shape), tuple(sorted(aircraft)))
        now = self.clock()
        with self._lock:
            cached = self._coverage.get(incident_id)
        if cached and (cached["key"] == key or (
                cached["shape"] == shape and (now - cached["at"]).total_seconds() < COVERAGE_SECONDS)):
            # Neue Flugdaten erst nach einer Weile; neue Quadranten sofort.
            return cached["value"]
        strips = []
        with self._engine.connect() as connection:
            for serial in sorted(aircraft):
                rows = connection.execute(
                    select(drone_records.c.received_at, drone_records.c.longitude, drone_records.c.latitude,
                           drone_records.c.elevation, drone_records.c.gimbal_pitch)
                    .where(drone_records.c.incident_id == incident_id, drone_records.c.serial == serial,
                           drone_records.c.latitude.is_not(None))
                    .order_by(drone_records.c.id)
                ).all()
                points = [(parse_time(row.received_at).timestamp(), row.longitude, row.latitude,
                           row.elevation, row.gimbal_pitch) for row in rows]
                strips += coverage_rules.segments(points)
        value = {
            "fov_degrees": coverage_rules.FOV_DEGREES,
            "strips": coverage_rules.strips_geojson(strips),
            "items": {
                str(item["id"]): round(100 * coverage_rules.covered_fraction(
                    item["geometry"]["coordinates"][0], strips))
                for item in items
            },
        }
        with self._lock:
            self._coverage[incident_id] = {"key": key, "shape": shape, "at": now, "value": value}
        return value

    def coverage_percent(self, incident_id: int) -> dict[str, int]:
        """Letzter berechneter Anteil je Quadrant (ohne neu zu rechnen)."""

        with self._lock:
            cached = self._coverage.get(incident_id)
        return dict(cached["value"]["items"]) if cached else {}
