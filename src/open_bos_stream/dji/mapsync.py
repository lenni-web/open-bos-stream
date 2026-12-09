"""Quadranten auf der Karte von DJI Pilot 2 (Cloud API, Map Elements).

Pilot 2 holt die Ebenen per HTTP und erfährt Änderungen über den WebSocket.
Je laufendem Einsatz gibt es eine gesperrte Ebene (Quadranten und Einsatzort),
dazu die von Pilot verlangte geteilte Ebene für dort gezeichnete Elemente.
Jede Verbindung vergleicht ihren letzten Stand mit dem aktuellen; so gelten
auch Rechteänderungen und Einsatzende ohne eigene Meldungen.
"""

from __future__ import annotations

import json
import math
import re
import time
import uuid
from datetime import datetime

from sqlalchemy import delete, func, insert, select, update

from open_bos_stream.auth.identity import display_name
from open_bos_stream.auth.permissions import VIEW, may
from open_bos_stream.db.schema import MAP_ITEM_STATUS, pilot_elements
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.marks import IncidentMarks, mark_title
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError, IncidentService


# Nur diese Farben kennt DJI. "searching" nennt die Doku "orange".
COLORS = {
    "open": "#2D8CF0",
    "assigned": "#FFBB00",
    "searching": "#B620E0",
    "done": "#19BE6B",
    "finding": "#E23C39",
}
POSITION_COLOR = "#E23C39"
FINDING_COLOR = "#E23C39"
SIGN_COLOR = "#2D8CF0"
# In Pilot 2 gesetzter Punkt, der als Fund gilt: Name beginnt mit „Fund“.
FINDING_NAME = re.compile(r"^\s*fund\b[\s:·-]*(?P<label>.*)$", re.IGNORECASE)

# Ebenentypen der Cloud API: eigene bzw. von Pilot geteilte Ebene.
GROUP_CUSTOM = 0
GROUP_SHARED = 2
# Name der geteilten Ebene in Pilot 2 und auf der Einsatzkarte.
SHARED_NAME = "Von den Fernsteuerungen"

ELEMENT_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
DRAWN_COLOR = "#2D8CF0"
# Anzeige für Zeichnungen einer Fernsteuerung ohne Wehr.
SHARED_LABEL = "Open BOS Drohnen"
MAX_RESOURCE_BYTES = 20_000
MAX_ELEMENTS_PER_CONTROLLER = 500
KEEP_DAYS = 30
# Ab so vielen Änderungen einer Ebene lädt Pilot sie besser neu.
REFRESH_FROM = 10
# Zeichnungen gehören zu einem Einsatz, wenn sie seit Einsatzbeginn höchstens
# so weit entfernt entstanden sind (wie im Bedienfeld der Einsatzkarte).
INCIDENT_RADIUS_M = 10_000


def _uuid(*parts) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, ":".join(["open-bos", *map(str, parts)])))


SHARED_GROUP_ID = _uuid("pilot-shared")


def group_id(incident_id: int) -> str:
    return _uuid("incident", incident_id)


def _closed(geometry: dict) -> dict:
    """Flächen mit geschlossenem Ring: Pilot 2 lässt den Endpunkt weg, die
    Einsatzkarte zöge dann die letzte Kante nicht."""

    def close(ring):
        if isinstance(ring, list) and len(ring) > 2 and ring[0] != ring[-1]:
            return [*ring, ring[0]]
        return ring

    coordinates = geometry.get("coordinates")
    if geometry.get("type") == "Polygon" and isinstance(coordinates, list):
        return geometry | {"coordinates": [close(ring) for ring in coordinates]}
    if geometry.get("type") == "MultiPolygon" and isinstance(coordinates, list):
        return geometry | {"coordinates": [
            [close(ring) for ring in polygon] if isinstance(polygon, list) else polygon
            for polygon in coordinates]}
    return geometry


def _millis(value) -> int:
    try:
        return int(datetime.fromisoformat(str(value)).timestamp() * 1000)
    except ValueError:
        return 0


def _distance(first, second) -> float:
    lon1, lat1 = first
    lon2, lat2 = second
    radians = math.pi / 180
    x = (lon2 - lon1) * radians * math.cos((lat1 + lat2) / 2 * radians)
    y = (lat2 - lat1) * radians
    return math.hypot(x, y) * 6371008.8


def _first_point(geometry: dict):
    """Erster Punkt einer Geometrie als ``[lon, lat]`` oder ``None``."""

    point = geometry.get("coordinates") if isinstance(geometry, dict) else None
    while isinstance(point, list) and point and isinstance(point[0], list):
        point = point[0]
    if isinstance(point, list) and len(point) >= 2 \
            and all(isinstance(value, (int, float)) for value in point[:2]):
        return [float(point[0]), float(point[1])]
    return None


def _element(element_id: str, name: str, kind: int, geometry: dict, color: str,
             created: int, updated: int, user_name: str) -> dict:
    return {
        "id": element_id,
        "name": name,
        "create_time": created,
        "update_time": updated,
        "resource": {
            "type": kind,
            "user_name": user_name,
            "content": {
                "type": "Feature",
                "properties": {"color": color, "clampToGround": True},
                "geometry": geometry,
            },
        },
    }


def _coverage_label(percent) -> str:
    """Überflogener Anteil in Zehnerschritten (sonst ändert sich der Name ständig)."""

    if not isinstance(percent, (int, float)) or percent < 5:
        return ""
    return f" · {int(round(percent / 10) * 10)} % überflogen"


def _incident_group(incident: dict, items: list[dict], marks: list[dict] | None = None,
                    coverage: dict | None = None) -> dict:
    title = " · ".join(part for part in (incident["code"], incident.get("keyword")) if part)
    if incident.get("exercise"):
        title = f"ÜBUNG {title}"
    elements = {}
    created = _millis(incident.get("created_at"))
    if incident.get("latitude") is not None and incident.get("longitude") is not None:
        element_id = _uuid("position", incident["id"])
        elements[element_id] = _element(
            element_id, "ÜBUNG Einsatzort" if incident.get("exercise") else "Einsatzort", 0,
            {"type": "Point", "coordinates": [incident["longitude"], incident["latitude"]]},
            POSITION_COLOR, created, created, "Open BOS",
        )
    for item in items:
        element_id = _uuid("item", incident["id"], item["id"])
        status = MAP_ITEM_STATUS.get(item["status"], item["status"])
        elements[element_id] = _element(
            element_id,
            f"{item['name']} · {status}{_coverage_label((coverage or {}).get(str(item['id'])))}", 2,
            item["geometry"], COLORS.get(item["status"], COLORS["open"]),
            _millis(item["created_at"]), _millis(item["updated_at"]), "Open BOS",
        )
    for mark in marks or []:
        element_id = _uuid("mark", incident["id"], mark["id"])
        elements[element_id] = _element(
            element_id, mark_title(mark)[:100], 0,
            {"type": "Point", "coordinates": [mark["longitude"], mark["latitude"]]},
            FINDING_COLOR if mark["kind"] == "finding" else SIGN_COLOR,
            _millis(mark["created_at"]), _millis(mark["updated_at"]), "Open BOS",
        )
    return {"name": title, "type": GROUP_CUSTOM, "is_lock": True,
            "create_time": created, "elements": elements}


class PilotMap:
    def __init__(self, incidents_service: IncidentService, clock=time.time, *,
                 coverage=None, incident_for=None, on_finding=None) -> None:
        self.incidents = incidents_service
        self.clock = clock
        # Überflogener Anteil je Quadrant: Einsatz-ID → {Quadrant-ID: Prozent}.
        self.coverage = coverage or (lambda incident_id: {})
        # Einsatz einer Fernsteuerung (Seriennummer → Einsatz-ID oder None).
        self.incident_for = incident_for or (lambda serial: None)
        # Neuer Fund aus Pilot 2: (Einsatz, Fund) für Push-Meldungen.
        self.on_finding = on_finding or (lambda incident, mark: None)

    @property
    def _engine(self):
        return self.incidents.org.db.engine

    def _now(self) -> int:
        return int(self.clock() * 1000)

    # -----------------------------------------------------
    # Stand für eine Fernsteuerung
    # -----------------------------------------------------

    @staticmethod
    def _visible_element(user: dict, row) -> bool:
        if row.user_id == user["user_id"]:
            return True
        return row.organization_id is not None and may(user, "drones", VIEW, row.organization_id)

    def _unit_label(self, organization_id: int | None, cache: dict) -> str:
        """Kurzname der Wehr, die gezeichnet hat; nie der Name der Person.

        Fernsteuerungen werden geteilt. Wer angemeldet war, steht weiter in
        ``pilot_elements.user_id``/``user_name``, wird aber nicht angezeigt.
        """

        if organization_id not in cache:
            organization = self.incidents.org.organization(organization_id) if organization_id else None
            cache[organization_id] = (
                (organization["short_name"] or organization["name"]) if organization else SHARED_LABEL)
        return cache[organization_id]

    def _shared_group(self, user: dict) -> dict:
        labels: dict = {}
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(pilot_elements).order_by(pilot_elements.c.created_ms, pilot_elements.c.id)
            ).all()
        elements = {}
        for row in rows:
            if not self._visible_element(user, row):
                continue
            resource = json.loads(row.resource)
            elements[row.id] = {
                "id": row.id,
                "name": row.name,
                "create_time": row.created_ms,
                "update_time": row.updated_ms,
                "resource": resource | {"user_name": self._unit_label(row.organization_id, labels)},
                "serial": row.serial,
            }
        return {"name": SHARED_NAME, "type": GROUP_SHARED, "is_lock": False,
                "create_time": 0, "elements": elements}

    def snapshot(self, user: dict) -> dict[str, dict]:
        """Ebenen mit Elementen: geteilte Ebene und laufende Einsätze."""

        result = {SHARED_GROUP_ID: self._shared_group(user)}
        incident_map = IncidentMap(self.incidents)
        marks = IncidentMarks(self.incidents)
        for incident in self.incidents.visible(user, status="running"):
            result[group_id(incident["id"])] = _incident_group(
                incident, incident_map.items(incident["id"]), marks.items(incident["id"]),
                self.coverage(incident["id"]))
        return result

    @staticmethod
    def groups(snapshot: dict, wanted: list[str] | None = None) -> list[dict]:
        """Antwort für ``GET element-groups``."""

        return [
            {
                "id": key,
                "name": group["name"],
                "type": group["type"],
                "is_lock": group["is_lock"],
                "create_time": group["create_time"],
                "elements": [
                    {name: value for name, value in element.items() if name != "serial"}
                    for element in group["elements"].values()
                ],
            }
            for key, group in snapshot.items()
            if not wanted or key in wanted
        ]

    def drawn_features(self, user: dict) -> dict:
        """In Pilot 2 gezeichnete Elemente als GeoJSON für die Einsatzkarte."""

        features = []
        for element in self._shared_group(user)["elements"].values():
            content = element["resource"].get("content") or {}
            geometry = content.get("geometry")
            if not isinstance(geometry, dict):
                continue
            color = (content.get("properties") or {}).get("color")
            features.append({
                "type": "Feature",
                "id": element["id"],
                "geometry": _closed(geometry),
                "properties": {
                    "id": element["id"],
                    "created": element["create_time"],
                    "name": element["name"],
                    "color": color if isinstance(color, str) and HEX_COLOR.match(color) else DRAWN_COLOR,
                    "user_name": element["resource"].get("user_name") or "",
                    "updated": element["update_time"],
                },
            })
        return {"type": "FeatureCollection", "features": features}

    # -----------------------------------------------------
    # In Pilot gezeichnete Elemente
    # -----------------------------------------------------

    @staticmethod
    def _clean_resource(kind, content) -> str:
        if kind not in (0, 1, 2) or not isinstance(content, dict) \
                or not isinstance(content.get("geometry"), dict):
            raise IncidentError("Ungültiges Kartenelement.")
        try:
            text = json.dumps({"type": kind, "content": content}, allow_nan=False)
        except ValueError as exc:
            raise IncidentError("Ungültiges Kartenelement.") from exc
        if len(text.encode()) > MAX_RESOURCE_BYTES:
            raise IncidentError("Das Kartenelement ist zu groß.")
        return text

    def _row(self, connection, element_id: str):
        return connection.execute(
            select(pilot_elements).where(pilot_elements.c.id == element_id)
        ).first()

    def _own_row(self, connection, user: dict, element_id: str):
        row = self._row(connection, element_id)
        if row is None or not self._visible_element(user, row):
            raise LookupError("Kartenelement nicht gefunden.")
        return row

    def create(self, user: dict, controller: dict, group: str, element_id: str,
               name: str, resource: dict) -> str:
        if group != SHARED_GROUP_ID:
            raise IncidentError("Diese Ebene ist gesperrt.")
        if not ELEMENT_ID.match(element_id or ""):
            raise IncidentError("Ungültige Kennung.")
        values = {
            "name": str(name or "")[:100],
            "resource": self._clean_resource(resource.get("type"), resource.get("content")),
            "updated_ms": self._now(),
        }
        with self.incidents._lock, self._engine.begin() as connection:
            connection.execute(delete(pilot_elements).where(
                pilot_elements.c.updated_ms < self._now() - KEEP_DAYS * 86_400_000))
            if self._row(connection, element_id) is not None:
                # Wiederholte Anfrage: vorhandenes Element überschreiben.
                self._own_row(connection, user, element_id)
                connection.execute(update(pilot_elements)
                                   .where(pilot_elements.c.id == element_id).values(**values))
                return element_id
            count = connection.execute(
                select(func.count()).select_from(pilot_elements)
                .where(pilot_elements.c.serial == controller["serial"])
            ).scalar_one()
            if count >= MAX_ELEMENTS_PER_CONTROLLER:
                raise IncidentError("Zu viele gezeichnete Elemente. Bitte alte löschen.")
            connection.execute(insert(pilot_elements).values(
                id=element_id,
                serial=controller["serial"],
                user_id=user["user_id"],
                organization_id=controller["organization_id"],
                user_name=str(display_name(user))[:80],
                created_ms=values["updated_ms"],
                **values,
            ))
        self._report_finding(user, controller, element_id)
        return element_id

    def _report_finding(self, user: dict, controller: dict, element_id: str) -> None:
        """Punkt namens „Fund …“ gleich als Fund in den Einsatz übernehmen.

        Einsatz ist der ihrer Drohne bzw. der einzige laufende ihrer Wehr.
        Ohne eindeutigen Einsatz oder Recht bleibt es eine Zeichnung, die
        sich auf der Einsatzkarte übernehmen lässt.
        """

        with self._engine.connect() as connection:
            row = self._row(connection, element_id)
        match = FINDING_NAME.match(str(row.name or "")) if row else None
        if match is None:
            return
        incident_id = self.incident_for(controller["serial"])
        if incident_id is None:
            return
        try:
            self.take_over_point(user, element_id, incident_id, label=match["label"],
                                 actor=f"{display_name(user)} (Fernsteuerung {self._unit_label(row.organization_id, {})})")
        except (IncidentError, IncidentAccessError, LookupError):
            return

    def update(self, user: dict, element_id: str, name: str | None, content: dict | None) -> str:
        with self.incidents._lock, self._engine.begin() as connection:
            row = self._own_row(connection, user, element_id)
            values: dict = {"updated_ms": self._now()}
            if name is not None:
                values["name"] = str(name)[:100]
            if content is not None:
                kind = json.loads(row.resource)["type"]
                values["resource"] = self._clean_resource(kind, content)
            connection.execute(update(pilot_elements)
                               .where(pilot_elements.c.id == element_id).values(**values))
        return element_id

    def take_over(self, user: dict, element_id: str, incident_id: int, incident_map) -> int:
        """Fläche aus Pilot 2 als Quadrant des Einsatzes übernehmen.

        Danach ist sie ein normaler Quadrant (Status, Zuständigkeit, Bericht,
        in Pilot 2 in der gesperrten Einsatz-Ebene); die Zeichnung entfällt,
        damit die Fläche nicht doppelt auf der Karte liegt.
        """

        with self._engine.connect() as connection:
            row = self._own_row(connection, user, element_id)
        content = json.loads(row.resource).get("content") or {}
        geometry = content.get("geometry") or {}
        if geometry.get("type") != "Polygon":
            raise IncidentError("Nur Flächen lassen sich als Quadrant übernehmen.")
        base = " ".join(str(row.name or "").split())[:32] or "Fernsteuerung"
        names = {item["name"].casefold() for item in incident_map.items(incident_id)}
        name = base
        for number in range(2, 100):
            if name.casefold() not in names:
                break
            name = f"{base} {number}"
        created = incident_map.add_item(user, incident_id, name=name, geometry=geometry)
        with self.incidents._lock, self._engine.begin() as connection:
            connection.execute(delete(pilot_elements).where(pilot_elements.c.id == element_id))
        self.incidents.record(
            incident_id, f"Quadrant {name} von der Fernsteuerung übernommen ({self._unit_label(row.organization_id, {})})",
            actor=display_name(user), kind="map")
        return created["id"]

    def take_over_point(self, user: dict, element_id: str, incident_id: int, *, kind: str = "finding",
                        symbol: str = "", label: str | None = None, actor: str | None = None) -> dict:
        """Punkt aus Pilot 2 als Fund (oder Zeichen) des Einsatzes übernehmen."""

        with self._engine.connect() as connection:
            row = self._own_row(connection, user, element_id)
        content = json.loads(row.resource).get("content") or {}
        point = (content.get("geometry") or {})
        if point.get("type") != "Point" or _first_point(point) is None:
            raise IncidentError("Nur Punkte lassen sich als Fund übernehmen.")
        lon, lat = _first_point(point)
        if label is None:
            match = FINDING_NAME.match(str(row.name or ""))
            label = match["label"] if match else str(row.name or "")
        mark = IncidentMarks(self.incidents).add(
            user, incident_id, kind=kind, symbol=symbol, latitude=lat, longitude=lon,
            label=label, origin="pilot", actor=actor)
        with self.incidents._lock, self._engine.begin() as connection:
            connection.execute(delete(pilot_elements).where(pilot_elements.c.id == element_id))
        if kind == "finding":
            incident = self.incidents.get(incident_id)
            if incident is not None:
                self.on_finding(incident, mark)
        return mark

    # -----------------------------------------------------
    # Einsatzende
    # -----------------------------------------------------

    def _scope(self, incident: dict, incident_map: IncidentMap, until: int) -> dict:
        if incident.get("latitude") is not None and incident.get("longitude") is not None:
            anchors = [[incident["longitude"], incident["latitude"]]]
        else:
            anchors = [point for point in (_first_point(item["geometry"])
                                           for item in incident_map.items(incident["id"])) if point]
        return {"organizations": set(incident["organization_ids"]), "anchors": anchors,
                "since": _millis(incident.get("created_at")), "until": until}

    @staticmethod
    def _belongs(row, scope: dict) -> bool:
        if row.organization_id not in scope["organizations"]:
            return False
        if not scope["since"] <= row.created_ms <= scope["until"]:
            return False
        if not scope["anchors"]:
            return True
        point = _first_point((json.loads(row.resource).get("content") or {}).get("geometry"))
        return point is not None and any(
            _distance(anchor, point) <= INCIDENT_RADIUS_M for anchor in scope["anchors"])

    def end_incident(self, incident_id: int) -> list[str]:
        """Nicht übernommene Zeichnungen eines beendeten Einsatzes löschen.

        Gemeint sind Zeichnungen der beteiligten Wehren zwischen Einsatzbeginn
        und -ende, höchstens 10 km vom Einsatz entfernt. Gehört eine Zeichnung
        auch zu einem anderen laufenden Einsatz, bleibt sie. Übernommene
        Quadranten sind Teil des Einsatzes und bleiben ohnehin erhalten.
        """

        incident = self.incidents.get(incident_id)
        if incident is None or incident["status"] == "running":
            return []
        incident_map = IncidentMap(self.incidents)
        now = self._now()
        ended = _millis(incident.get("ended_at"))
        # Zeiten im Einsatz sind sekundengenau: die ganze letzte Sekunde zählt mit.
        scope = self._scope(incident, incident_map, ended + 999 if ended else now)
        others = [self._scope(other, incident_map, now)
                  for other in self.incidents.list(status="running")]
        with self.incidents._lock, self._engine.begin() as connection:
            rows = connection.execute(
                select(pilot_elements).order_by(pilot_elements.c.created_ms, pilot_elements.c.id)
            ).all()
            gone = [row for row in rows if self._belongs(row, scope)
                    and not any(self._belongs(row, other) for other in others)]
            if gone:
                connection.execute(delete(pilot_elements).where(
                    pilot_elements.c.id.in_([row.id for row in gone])))
        if gone:
            labels = ", ".join(" ".join(str(row.name or "").split()) or "ohne Namen" for row in gone)
            self.incidents.record(
                incident_id,
                f"{len(gone)} nicht übernommene Zeichnung(en) der Fernsteuerungen "
                f"mit dem Einsatzende entfernt: {labels}",
                kind="map")
        return [row.id for row in gone]

    def remove(self, user: dict, element_id: str) -> str:
        with self.incidents._lock, self._engine.begin() as connection:
            self._own_row(connection, user, element_id)
            connection.execute(delete(pilot_elements).where(pilot_elements.c.id == element_id))
        return element_id


# ----------------------------------------------------------------------
# Änderungen für den WebSocket
# ----------------------------------------------------------------------


def _message(code: str, data: dict, now: int) -> dict:
    return {"biz_code": code, "version": "1.0", "timestamp": now, "data": data}


def _push(element: dict, group: str) -> dict:
    return {"id": element["id"], "group_id": group, "name": element["name"],
            "resource": element["resource"]}


def _same(first: dict, second: dict) -> bool:
    return first["name"] == second["name"] and first["resource"] == second["resource"]


def changes(old: dict, new: dict, serial: str, now: int) -> list[dict]:
    """Meldungen, die ``old`` auf den Stand ``new`` bringen.

    Eigene Elemente der Fernsteuerung ``serial`` werden nicht zurückgemeldet.
    Verschwindet eines davon auf dem Server (übernommen, Einsatzende), lädt
    sie die Ebene neu; ein Löschen von ihr selbst kostet so nur ein Neuladen.
    """

    messages: list[dict] = []
    refresh: list[str] = []
    for key in sorted(set(old) | set(new)):
        before = old.get(key, {}).get("elements", {})
        after = new.get(key, {}).get("elements", {})
        if key not in old:
            refresh.append(key)
            continue
        found = []
        own_gone = False
        for element_id, element in before.items():
            if element_id in after:
                continue
            if element.get("serial") == serial:
                own_gone = True
            else:
                found.append(_message("map_element_delete", {"id": element_id, "group_id": key}, now))
        for element_id, element in after.items():
            if element.get("serial") == serial:
                continue
            if element_id not in before:
                found.append(_message("map_element_create", _push(element, key), now))
            elif not _same(before[element_id], element):
                found.append(_message("map_element_update", _push(element, key), now))
        if key not in new:
            # Einsatz beendet: Elemente einzeln entfernen, dann die Ebenen neu laden.
            messages += found
            refresh.append(key)
        elif len(found) > REFRESH_FROM or own_gone:
            refresh.append(key)
        else:
            messages += found
            if old[key]["name"] != new[key]["name"]:
                refresh.append(key)
    if refresh:
        messages.append(_message("map_group_refresh", {"ids": refresh}, now))
    return messages


def refresh_all(snapshot: dict, now: int) -> dict:
    """Nach (Wieder-)Verbinden: alle Ebenen neu laden."""

    return _message("map_group_refresh", {"ids": list(snapshot)}, now)
