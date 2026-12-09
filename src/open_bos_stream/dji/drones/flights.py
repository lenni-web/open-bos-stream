"""Flugbuch und Akkus: Flüge aus den Flugdaten ableiten, Akkus verfolgen.

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.

Ein Flug beginnt mit dem ersten Flugzustand „in der Luft“ (``mode_code``)
und endet mit einem Bodenzustand oder nach ``FLIGHT_GAP`` ohne Nachricht.
Laufende Flüge stehen sofort mit ``open`` in der Datenbank und werden
regelmäßig nachgeführt; so bleibt auch nach einem Neustart der Flug bis
zur letzten Nachricht erhalten. Pilot ist das Konto, das zuletzt an der
Fernsteuerung über ``/dji`` angemeldet war; Admins der Wehr können ihn
korrigieren (geteilte Fernsteuerungen).
"""

from __future__ import annotations

import csv
import io
import json
import math
from collections.abc import Iterator
from datetime import datetime, timedelta

from sqlalchemy import delete, insert, or_, select, update

from open_bos_stream.auth.identity import display_name
from open_bos_stream.auth.permissions import MANAGE, VIEW, allowed_orgs, may
from open_bos_stream.db.schema import (
    dji_devices,
    drone_batteries,
    flights,
    incidents,
    memberships,
    users,
)
from open_bos_stream.dji import batteries as battery_rules
from open_bos_stream.dji.telemetry import AIRBORNE_MODES, GROUND_MODES, batteries
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError, parse_time

from open_bos_stream.dji.drones.base import FLIGHT_GAP, stamp

# Laufende Flüge so oft in die Datenbank schreiben.
FLIGHT_SAVE = timedelta(seconds=30)
# Kürzere „Flüge“ (Hüpfer, Fehlmeldungen) zählen nicht.
MIN_FLIGHT_SECONDS = 15
# Akkuwerte höchstens so oft speichern (Hinweise sofort).
BATTERY_SAVE = timedelta(seconds=60)
# Sprünge, die keine echte Bewegung sind (GPS-Ausreißer).
MAX_STEP_M = 500
FLIGHT_CSV_COLUMNS = (
    "beginn", "ende", "dauer_min", "drohne", "seriennummer", "pilot", "wehr",
    "einsatz", "max_hoehe_m", "max_entfernung_m", "strecke_m", "akku_start_prozent",
    "akku_ende_prozent", "akkus", "notiz",
)


def distance_m(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Abstand zweier Punkte ``(lon, lat)`` in Metern (für kurze Strecken)."""

    lon1, lat1 = first
    lon2, lat2 = second
    radians = math.pi / 180
    x = (lon2 - lon1) * radians * math.cos((lat1 + lat2) / 2 * radians)
    y = (lat2 - lat1) * radians
    return math.hypot(x, y) * 6371008.8


def _cell(text) -> str:
    # Keine Formeln aus Namen in der Tabellenkalkulation.
    text = "" if text is None else str(text)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@") else text


class DroneFlights:
    # -----------------------------------------------------
    # Pilot an der Fernsteuerung
    # -----------------------------------------------------

    def note_operator(self, user: dict, serial: str) -> None:
        """Wer sich an der Fernsteuerung anmeldet, fliegt (bis zum Nächsten)."""

        with self._engine.begin() as connection:
            connection.execute(
                update(dji_devices).where(dji_devices.c.serial == serial).values(
                    operator_user_id=user.get("user_id"),
                    operator_name=str(display_name(user))[:120],
                    operator_at=stamp(self.clock()),
                )
            )

    # -----------------------------------------------------
    # Flüge erkennen (aus handle(), unter self._lock)
    # -----------------------------------------------------

    def _fly(self, device: dict, values: dict, data: dict, now: datetime, incident_id) -> None:
        serial = device["serial"]
        flight = self._airborne.get(serial)
        if flight is not None and now - flight["at"] > FLIGHT_GAP:
            self._land(serial)
            flight = None
        mode = values.get("mode_code")
        if mode is None:
            self._track_batteries(device, data, now, flight)
            return
        if mode in AIRBORNE_MODES:
            if flight is None:
                flight = self._takeoff(device, values, now, incident_id)
            self._advance(flight, values, now, incident_id)
            self._track_batteries(device, data, now, flight)
            if now - flight["saved"] >= FLIGHT_SAVE:
                self._save_flight(flight)
        elif flight is not None and mode in GROUND_MODES:
            self._advance(flight, values, now, incident_id)
            self._track_batteries(device, data, now, flight)
            self._land(serial)
        else:
            self._track_batteries(device, data, now, flight)

    def _takeoff(self, device: dict, values: dict, now: datetime, incident_id) -> dict:
        controller = self.device(device["gateway_serial"]) if device.get("gateway_serial") else None
        position = (values["longitude"], values["latitude"]) if "latitude" in values else None
        row = {
            "serial": device["serial"],
            "drone_name": device["name"] or device["model"],
            "controller_serial": device.get("gateway_serial"),
            "organization_id": device["organization_id"],
            "incident_id": incident_id,
            "pilot_user_id": (controller or {}).get("operator_user_id"),
            "pilot_name": (controller or {}).get("operator_name") or "",
            "started_at": stamp(now),
            "ended_at": stamp(now),
            "open": True,
            "start_latitude": position[1] if position else None,
            "start_longitude": position[0] if position else None,
            "battery_start": values.get("battery"),
            "battery_end": values.get("battery"),
        }
        with self._engine.begin() as connection:
            flight_id = connection.execute(insert(flights).values(**row)).inserted_primary_key[0]
        flight = {
            "id": flight_id, "serial": device["serial"], "started": now, "at": now, "saved": now,
            "max_height": None, "max_distance": None, "path": 0.0, "last": position,
            "start": position, "battery_start": values.get("battery"),
            "battery_end": values.get("battery"), "batteries": set(), "incident_id": incident_id,
        }
        self._airborne[device["serial"]] = flight
        return flight

    @staticmethod
    def _advance(flight: dict, values: dict, now: datetime, incident_id) -> None:
        flight["at"] = now
        if flight["incident_id"] is None and incident_id is not None:
            flight["incident_id"] = incident_id
        height = values.get("elevation")
        if height is not None:
            flight["max_height"] = height if flight["max_height"] is None else max(flight["max_height"], height)
        if "latitude" in values:
            position = (values["longitude"], values["latitude"])
            if flight["start"] is None:
                flight["start"] = position
            if flight["last"] is not None:
                step = distance_m(flight["last"], position)
                if step <= MAX_STEP_M:
                    flight["path"] += step
            flight["last"] = position
            reach = values.get("home_distance")
            if reach is None and flight["start"] is not None:
                reach = distance_m(flight["start"], position)
            if reach is not None:
                flight["max_distance"] = reach if flight["max_distance"] is None else max(flight["max_distance"], reach)
        if values.get("battery") is not None:
            if flight["battery_start"] is None:
                flight["battery_start"] = values["battery"]
            flight["battery_end"] = values["battery"]

    def _flight_values(self, flight: dict, *, open_: bool) -> dict:
        duration = int((flight["at"] - flight["started"]).total_seconds())
        return {
            "ended_at": stamp(flight["at"]),
            "open": open_,
            "duration_s": max(0, duration),
            "max_height_m": round(flight["max_height"], 1) if flight["max_height"] is not None else None,
            "max_distance_m": round(flight["max_distance"], 1) if flight["max_distance"] is not None else None,
            "path_m": round(flight["path"], 1),
            "start_latitude": flight["start"][1] if flight["start"] else None,
            "start_longitude": flight["start"][0] if flight["start"] else None,
            "battery_start": flight["battery_start"],
            "battery_end": flight["battery_end"],
            "batteries": json.dumps(sorted(flight["batteries"])),
            "incident_id": flight["incident_id"],
        }

    def _save_flight(self, flight: dict) -> None:
        flight["saved"] = flight["at"]
        with self._engine.begin() as connection:
            connection.execute(
                update(flights).where(flights.c.id == flight["id"])
                .values(**self._flight_values(flight, open_=True))
            )

    def _land(self, serial: str) -> None:
        flight = self._airborne.pop(serial, None)
        if flight is None:
            return
        values = self._flight_values(flight, open_=False)
        with self._engine.begin() as connection:
            if values["duration_s"] < MIN_FLIGHT_SECONDS:
                connection.execute(delete(flights).where(flights.c.id == flight["id"]))
                return
            connection.execute(update(flights).where(flights.c.id == flight["id"]).values(**values))
            for battery in flight["batteries"]:
                # Ladestand bei der Landung, auch wenn das Speichern gerade gedrosselt war.
                percent = self._battery_percent.get(battery)
                connection.execute(
                    update(drone_batteries).where(drone_batteries.c.serial == battery).values(
                        flights=drone_batteries.c.flights + 1,
                        flight_seconds=drone_batteries.c.flight_seconds + values["duration_s"],
                        **({"last_percent": percent} if percent is not None else {}),
                    )
                )
        for battery in flight["batteries"]:
            self._battery_events(battery, battery_rules.landing_events(
                self._battery_percent.get(battery, flight["battery_end"])), serial)

    def close_stale_flights(self) -> int:
        """Flüge ohne Nachricht seit ``FLIGHT_GAP`` beenden (Hintergrund)."""

        now = self.clock()
        with self._lock:
            stale = [serial for serial, flight in self._airborne.items() if now - flight["at"] > FLIGHT_GAP]
            for serial in stale:
                self._land(serial)
        return len(stale)

    def close_interrupted_flights(self) -> int:
        """Nach dem Start: Flüge, die beim Beenden noch offen waren, abschließen.

        Sie enden mit der letzten gespeicherten Nachricht (höchstens
        ``FLIGHT_SAVE`` zu früh). Zu kurze entfallen.
        """

        with self._lock, self._engine.begin() as connection:
            rows = connection.execute(select(flights.c.id, flights.c.duration_s)
                                      .where(flights.c.open.is_(True))).all()
            if self._airborne:
                rows = [row for row in rows if row.id not in {f["id"] for f in self._airborne.values()}]
            short = [row.id for row in rows if row.duration_s < MIN_FLIGHT_SECONDS]
            if short:
                connection.execute(delete(flights).where(flights.c.id.in_(short)))
            longer = [row.id for row in rows if row.duration_s >= MIN_FLIGHT_SECONDS]
            if longer:
                connection.execute(update(flights).where(flights.c.id.in_(longer)).values(open=False))
        return len(rows)

    # -----------------------------------------------------
    # Akkus (aus handle(), unter self._lock)
    # -----------------------------------------------------

    def _track_batteries(self, device: dict, data: dict, now: datetime, flight: dict | None) -> None:
        for item in batteries(data):
            serial = item["serial"]
            if flight is not None:
                flight["batteries"].add(serial)
            if item["percent"] is not None:
                self._battery_percent[serial] = item["percent"]
            seconds = (now - flight["started"]).total_seconds() if flight is not None else None
            events = battery_rules.flight_events(item["temperature"], seconds) if flight is not None else set()
            last = self._battery_saved.get(serial)
            if not events and last is not None and now - last < BATTERY_SAVE:
                continue
            self._battery_saved[serial] = now
            self._store_battery(device, item, now, events)

    def _store_battery(self, device: dict, item: dict, now: datetime, events: set[str]) -> None:
        """Werte speichern; neue Hinweise (Zustand und ``events``) melden."""

        serial = item["serial"]
        temperature = item["temperature"]
        with self._engine.begin() as connection:
            row = connection.execute(select(drone_batteries).where(drone_batteries.c.serial == serial)).first()
            values = {"aircraft_serial": device["serial"], "last_seen": stamp(now)}
            for key, column in (("cycles", "cycles"), ("high_voltage_days", "high_voltage_days"),
                                ("percent", "last_percent"), ("temperature", "last_temperature")):
                if item[key] is not None:
                    values[column] = item[key]
            if temperature is not None:
                values["max_temperature"] = temperature if row is None or row.max_temperature is None \
                    else max(row.max_temperature, temperature)
                values["min_temperature"] = temperature if row is None or row.min_temperature is None \
                    else min(row.min_temperature, temperature)
            if row is None:
                connection.execute(insert(drone_batteries).values(serial=serial, first_seen=stamp(now), **values))
                before = set()
            else:
                connection.execute(update(drone_batteries).where(drone_batteries.c.serial == serial).values(**values))
                before = set(json.loads(row.warnings or "[]"))
            events = events | {key for key in before if key in battery_rules.EVENT_WARNINGS}
            now_state = battery_rules.state_warnings(
                values.get("cycles", row.cycles if row else None),
                values.get("high_voltage_days", row.high_voltage_days if row else None))
            after = events | now_state
            if after != before:
                connection.execute(update(drone_batteries).where(drone_batteries.c.serial == serial)
                                   .values(warnings=json.dumps(battery_rules.ordered(after))))
        self._announce_battery(serial, after - before, device["serial"])

    def _battery_events(self, serial: str, events: set[str], aircraft_serial: str) -> None:
        if not events:
            return
        with self._engine.begin() as connection:
            row = connection.execute(select(drone_batteries).where(drone_batteries.c.serial == serial)).first()
            if row is None:
                return
            before = set(json.loads(row.warnings or "[]"))
            after = before | events
            if after == before:
                return
            connection.execute(update(drone_batteries).where(drone_batteries.c.serial == serial)
                               .values(warnings=json.dumps(battery_rules.ordered(after))))
        self._announce_battery(serial, after - before, aircraft_serial)

    def _announce_battery(self, serial: str, new: set[str], aircraft_serial: str) -> None:
        if not new:
            return
        device = self.device(aircraft_serial)
        if device is None or device["organization_id"] is None:
            return
        texts = "; ".join(battery_rules.WARNINGS[key] for key in battery_rules.ordered(new))
        try:
            self.notify_battery(device, serial, texts)
        except Exception:  # Meldung darf die Aufzeichnung nie stören.
            pass

    # -----------------------------------------------------
    # Akkus ansehen und pflegen
    # -----------------------------------------------------

    def battery_list(self, user: dict) -> list[dict]:
        """Akkus der sichtbaren Drohnen, auffällige zuerst."""

        visible = {device["serial"]: device for device in self._all_devices()
                   if device["kind"] == "aircraft" and self.can_see(user, device)}
        with self._engine.connect() as connection:
            rows = connection.execute(select(drone_batteries).order_by(drone_batteries.c.serial)).all()
        result = []
        for row in rows:
            device = visible.get(row.aircraft_serial)
            if device is None:
                continue
            item = dict(row._mapping)
            item["warnings"] = battery_rules.describe(json.loads(row.warnings or "[]"))
            item["aircraft_name"] = device["name"] or device["model"]
            item["can_manage"] = self.can_manage(user, device)
            result.append(item)
        return sorted(result, key=lambda item: (item["retired"], not item["warnings"], item["aircraft_name"],
                                                item["serial"]))

    def update_battery(self, user: dict, serial: str, *, reset: bool = False,
                       note: str | None = None, retired: bool | None = None) -> dict:
        with self._engine.connect() as connection:
            row = connection.execute(select(drone_batteries).where(drone_batteries.c.serial == serial)).first()
        device = self.device(row.aircraft_serial) if row else None
        if row is None or device is None or not self.can_see(user, device):
            raise LookupError("Akku nicht gefunden.")
        if not self.can_manage(user, device):
            raise IncidentAccessError("Akkus pflegen Admins der Wehr.")
        values: dict = {}
        if reset:
            values["warnings"] = json.dumps(battery_rules.ordered(
                battery_rules.state_warnings(row.cycles, row.high_voltage_days)))
        if note is not None:
            values["note"] = str(note).strip()[:300]
        if retired is not None:
            values["retired"] = bool(retired)
        if values:
            with self._engine.begin() as connection:
                connection.execute(update(drone_batteries).where(drone_batteries.c.serial == serial).values(**values))
        return next(item for item in self.battery_list(user) if item["serial"] == serial)

    # -----------------------------------------------------
    # Flugbuch ansehen
    # -----------------------------------------------------

    @staticmethod
    def _can_edit_flight(user: dict, row) -> bool:
        return row.organization_id is not None and may(user, "drones", MANAGE, row.organization_id)

    @staticmethod
    def _can_see_flight(user: dict, row) -> bool:
        if row.pilot_user_id is not None and row.pilot_user_id == user.get("user_id"):
            return True
        return row.organization_id is not None and may(user, "drones", VIEW, row.organization_id)

    def _flight_rows(self, user: dict, *, serial=None, pilot_user_id=None, organization_id=None,
                     incident_id=None, since: str | None = None, until: str | None = None):
        query = select(flights, incidents.c.code, incidents.c.keyword, incidents.c.exercise).select_from(
            flights.outerjoin(incidents, flights.c.incident_id == incidents.c.id))
        if serial:
            query = query.where(flights.c.serial == serial)
        if pilot_user_id is not None:
            query = query.where(flights.c.pilot_user_id == pilot_user_id)
        if organization_id is not None:
            query = query.where(flights.c.organization_id == organization_id)
        if incident_id is not None:
            query = query.where(flights.c.incident_id == incident_id)
        if since:
            query = query.where(flights.c.started_at >= since)
        if until:
            query = query.where(flights.c.started_at < until)
        orgs = allowed_orgs(user, "drones", VIEW)
        if orgs is not None:
            # Grob vorfiltern, genau prüft _can_see_flight.
            query = query.where(or_(flights.c.pilot_user_id == user.get("user_id"),
                                    flights.c.organization_id.in_(orgs or {-1})))
        with self._engine.connect() as connection:
            rows = connection.execute(query.order_by(flights.c.started_at.desc(), flights.c.id.desc())).all()
        return [row for row in rows if self._can_see_flight(user, row)]

    def _flight_view(self, user: dict, row) -> dict:
        item = {key: value for key, value in row._mapping.items()}
        item["batteries"] = json.loads(row.batteries or "[]")
        item["can_edit"] = self._can_edit_flight(user, row)
        item["can_note"] = item["can_edit"] or (
            row.pilot_user_id is not None and row.pilot_user_id == user.get("user_id"))
        item["incident"] = ({"id": row.incident_id, "code": row.code, "keyword": row.keyword or "",
                             "exercise": bool(row.exercise)} if row.incident_id else None)
        for key in ("code", "keyword", "exercise"):
            item.pop(key, None)
        return item

    @staticmethod
    def _summaries(rows) -> dict:
        def add(table: dict, key, label: str, row) -> None:
            entry = table.setdefault(key, {"key": key, "name": label, "flights": 0, "seconds": 0, "last": ""})
            entry["flights"] += 1
            entry["seconds"] += row.duration_s or 0
            entry["last"] = max(entry["last"], row.started_at)

        pilots: dict = {}
        drones: dict = {}
        for row in rows:
            add(pilots, row.pilot_user_id, row.pilot_name or "ohne Pilot", row)
            add(drones, row.serial, row.drone_name or row.serial, row)
        order = lambda table: sorted(table.values(), key=lambda entry: (-entry["seconds"], entry["name"]))  # noqa: E731
        return {
            "flights": len(rows),
            "seconds": sum(row.duration_s or 0 for row in rows),
            "pilots": order(pilots),
            "drones": order(drones),
        }

    def flight_log(self, user: dict, *, serial=None, pilot_user_id=None, organization_id=None,
                   since: str | None = None, until: str | None = None, limit: int = 300) -> dict:
        """Flüge mit Kennzahlen je Pilot und Drohne (nur sichtbare)."""

        with self._lock:
            # Laufende Flüge mit dem aktuellen Stand zeigen.
            for flight in self._airborne.values():
                self._save_flight(flight)
        rows = self._flight_rows(user, serial=serial, pilot_user_id=pilot_user_id,
                                 organization_id=organization_id, since=since, until=until)
        return {
            "summary": self._summaries(rows),
            "flights": [self._flight_view(user, row) for row in rows[:limit]],
            "more": max(0, len(rows) - limit),
        }

    def my_flights(self, user: dict, since: str) -> dict:
        """Eigene Flüge seit ``since`` (für „Mein Konto“)."""

        rows = [row for row in self._flight_rows(user, pilot_user_id=user.get("user_id"), since=since)]
        return {"flights": len(rows), "seconds": sum(row.duration_s or 0 for row in rows),
                "last": rows[0].started_at if rows else None}

    def incident_flights(self, user: dict, incident_id: int) -> list[dict]:
        """Flüge eines Einsatzes; wer den Einsatz sieht, sieht seine Flüge."""

        query = select(flights).where(flights.c.incident_id == incident_id).order_by(flights.c.started_at)
        with self._engine.connect() as connection:
            rows = connection.execute(query).all()
        return [dict(row._mapping) | {"batteries": json.loads(row.batteries or "[]")} for row in rows]

    def drone_flight_totals(self, serials: list[str]) -> dict[str, dict]:
        """Flüge, Flugzeit und letzter Flug je Drohne (Seite „Drohnen“)."""

        if not serials:
            return {}
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(flights.c.serial, flights.c.duration_s, flights.c.started_at)
                .where(flights.c.serial.in_(serials))
            ).all()
        result: dict[str, dict] = {}
        for row in rows:
            entry = result.setdefault(row.serial, {"flights": 0, "seconds": 0, "last": ""})
            entry["flights"] += 1
            entry["seconds"] += row.duration_s or 0
            entry["last"] = max(entry["last"], row.started_at)
        return result

    def pilot_choices(self, user: dict, flight_id: int) -> list[dict]:
        """Mitglieder der Wehr eines Flugs, als Pilot wählbar."""

        row = self._flight(flight_id)
        if row is None or not self._can_see_flight(user, row):
            raise LookupError("Flug nicht gefunden.")
        if not self._can_edit_flight(user, row):
            raise IncidentAccessError("Den Piloten ändern Admins der Wehr.")
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(users.c.id, users.c.username, users.c.display_name)
                .select_from(users.join(memberships, memberships.c.user_id == users.c.id))
                .where(memberships.c.organization_id == row.organization_id, users.c.active.is_(True))
                .distinct()
            ).all()
        return sorted(({"id": item.id, "name": item.display_name or item.username} for item in rows),
                      key=lambda entry: entry["name"].casefold())

    def _flight(self, flight_id: int):
        with self._engine.connect() as connection:
            return connection.execute(select(flights).where(flights.c.id == flight_id)).first()

    def update_flight(self, user: dict, flight_id: int, *, pilot_user_id=..., note: str | None = None) -> dict:
        row = self._flight(flight_id)
        if row is None or not self._can_see_flight(user, row):
            raise LookupError("Flug nicht gefunden.")
        values: dict = {}
        if pilot_user_id is not ...:
            if not self._can_edit_flight(user, row):
                raise IncidentAccessError("Den Piloten ändern Admins der Wehr.")
            if pilot_user_id is None:
                values.update(pilot_user_id=None, pilot_name="")
            else:
                allowed = {entry["id"]: entry["name"] for entry in self.pilot_choices(user, flight_id)}
                if pilot_user_id not in allowed:
                    raise IncidentError("Pilot muss Mitglied der Wehr sein.")
                values.update(pilot_user_id=pilot_user_id, pilot_name=allowed[pilot_user_id])
        if note is not None:
            can_note = self._can_edit_flight(user, row) or (
                row.pilot_user_id is not None and row.pilot_user_id == user.get("user_id"))
            if not can_note:
                raise IncidentAccessError("Notizen tragen Pilot oder Admins der Wehr ein.")
            values["note"] = str(note).strip()[:300]
        if values:
            values["updated_by"] = str(display_name(user))[:80]
            with self._engine.begin() as connection:
                connection.execute(update(flights).where(flights.c.id == flight_id).values(**values))
        updated = self._flight_rows(user, serial=row.serial)
        return self._flight_view(user, next(item for item in updated if item.id == flight_id))

    def flights_csv(self, user: dict, **filters) -> Iterator[str]:
        rows = self._flight_rows(user, **filters)
        names: dict = {}

        def unit(organization_id) -> str:
            if organization_id not in names:
                organization = self.org.organization(organization_id) if organization_id else None
                names[organization_id] = (organization or {}).get("name", "")
            return names[organization_id]

        def line(values) -> str:
            buffer = io.StringIO()
            csv.writer(buffer, delimiter=";").writerow(values)
            return buffer.getvalue()

        def local(value: str) -> str:
            try:
                return parse_time(value).strftime("%d.%m.%Y %H:%M:%S")
            except IncidentError:
                return value

        yield "﻿" + line(FLIGHT_CSV_COLUMNS)
        for row in reversed(rows):
            incident = " ".join(part for part in (row.code, row.keyword) if part)
            yield line((
                local(row.started_at), local(row.ended_at), round((row.duration_s or 0) / 60, 1),
                _cell(row.drone_name), _cell(row.serial), _cell(row.pilot_name), _cell(unit(row.organization_id)),
                _cell(("ÜBUNG " if row.exercise else "") + incident if incident else ""),
                row.max_height_m, row.max_distance_m, row.path_m, row.battery_start, row.battery_end,
                _cell(", ".join(json.loads(row.batteries or "[]"))), _cell(row.note),
            ))
