"""Punkte auf der Einsatzkarte: Funde und taktische Zeichen.

Funde und Zeichen gehören zum Einsatz wie die Quadranten: Jede Änderung
erhöht ``incidents.map_revision`` (alle Karten laden neu), steht im
Einsatztagebuch und geht als Punkt an DJI Pilot 2. Gesetzt werden sie im
laufenden Einsatz von allen, die ihn bearbeiten dürfen.

Die Zeichen sind an die DV 102 („Taktische Zeichen“) angelehnt, aber
vereinfacht gezeichnet (``static/js/tactical-signs.js``); maßgeblich bleibt
die Vorschrift.
"""

from __future__ import annotations

import math
import re

from sqlalchemy import delete, func, insert, select, update

from open_bos_stream.auth.identity import display_name
from open_bos_stream.db.schema import MAP_MARK_KINDS, incident_marks
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.service import IncidentError, IncidentService, iso, local_now

MAX_MARKS = 300
ORIGINS = {"web": "Karte", "live": "Livebild", "pilot": "Fernsteuerung"}
SNAPSHOT_NAME = re.compile(r"^snapshot_[A-Za-z0-9_.-]{1,150}\.jpg$")

# Schlüssel und Bezeichnung; die Zeichnung liegt in static/js/tactical-signs.js.
TACTICAL_SIGNS = {
    "einsatzleitung": "Einsatzleitung",
    "drohnentrupp": "Drohnentrupp (UAS)",
    "trupp": "Trupp",
    "gruppe": "Gruppe",
    "zug": "Zug",
    "fahrzeug": "Fahrzeug Feuerwehr",
    "thw": "Einheit THW",
    "rettungsdienst": "Rettungsdienst",
    "polizei": "Polizei",
    "startplatz": "Start- und Landeplatz Drohne",
    "bereitstellungsraum": "Bereitstellungsraum",
    "sammelplatz": "Sammelplatz",
    "hubschrauber": "Landeplatz Hubschrauber",
    "wasser": "Wasserentnahmestelle",
    "gefahr": "Gefahr",
    "gefahr_strom": "Gefahr durch Elektrizität",
    "gefahr_gas": "Gefahr durch Gas",
    "gefahr_einsturz": "Einsturzgefahr",
    "gefahr_wasser": "Gefahr durch Wasser",
    "brand": "Brand",
    "person_vermisst": "Person vermisst",
    "person_gefunden": "Person gefunden",
    "person_verletzt": "Person verletzt",
    "absperrung": "Absperrung",
}


def _coordinate(latitude, longitude) -> tuple[float, float]:
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError) as exc:
        raise IncidentError("Ungültige Koordinate.") from exc
    if math.isnan(lat) or math.isnan(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise IncidentError("Ungültige Koordinate.")
    return round(lat, 7), round(lon, 7)


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def mark_title(mark: dict) -> str:
    """Kurzer Name eines Punkts (Tagebuch, Pilot 2, Bericht)."""

    if mark["kind"] == "finding":
        return f"Fund {mark['label']}".strip() if mark["label"] else "Fund"
    sign = TACTICAL_SIGNS.get(mark["symbol"], "Zeichen")
    return f"{sign}: {mark['label']}" if mark["label"] else sign


class IncidentMarks:
    def __init__(self, incidents_service: IncidentService) -> None:
        self.incidents = incidents_service

    @property
    def _engine(self):
        return self.incidents.org.db.engine

    def items(self, incident_id: int) -> list[dict]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(incident_marks).where(incident_marks.c.incident_id == incident_id)
                .order_by(incident_marks.c.created_at, incident_marks.c.id)
            ).all()
        result = []
        for row in rows:
            item = dict(row._mapping)
            item["title"] = mark_title(item)
            item["origin_label"] = ORIGINS.get(item["origin"], item["origin"])
            result.append(item)
        return result

    def get(self, incident_id: int, mark_id: int) -> dict:
        found = next((item for item in self.items(incident_id) if item["id"] == mark_id), None)
        if found is None:
            raise LookupError("Punkt nicht gefunden.")
        return found

    def add(self, user: dict, incident_id: int, *, kind: str, latitude, longitude,
            label: str = "", note: str = "", symbol: str = "", origin: str = "web",
            snapshot: str | None = None, actor: str | None = None) -> dict:
        IncidentMap(self.incidents).require_editable(user, incident_id)
        if kind not in MAP_MARK_KINDS:
            raise IncidentError("Unbekannte Art.")
        if origin not in ORIGINS:
            raise IncidentError("Unbekannte Herkunft.")
        if kind == "sign":
            if symbol not in TACTICAL_SIGNS:
                raise IncidentError("Unbekanntes taktisches Zeichen.")
        else:
            symbol = ""
        if snapshot is not None and not SNAPSHOT_NAME.match(snapshot):
            raise IncidentError("Ungültiger Snapshot.")
        lat, lon = _coordinate(latitude, longitude)
        actor = actor or display_name(user)
        now = iso(local_now())
        values = {
            "incident_id": incident_id, "kind": kind, "symbol": symbol,
            "label": _text(label, 60), "note": str(note or "").strip()[:300],
            "latitude": lat, "longitude": lon, "origin": origin, "snapshot": snapshot,
            "created_by": actor, "created_at": now, "updated_by": actor, "updated_at": now,
        }
        with self.incidents._lock, self._engine.begin() as connection:
            count = connection.execute(
                select(func.count()).select_from(incident_marks)
                .where(incident_marks.c.incident_id == incident_id)
            ).scalar_one()
            if count >= MAX_MARKS:
                raise IncidentError(f"Höchstens {MAX_MARKS} Funde und Zeichen je Einsatz.")
            mark_id = connection.execute(insert(incident_marks).values(**values)).inserted_primary_key[0]
            IncidentMap.bump(connection, incident_id)
            title = mark_title(values)
            where = f"{lat:.5f}, {lon:.5f}"
            if kind == "finding":
                text = f"{title} markiert ({ORIGINS[origin]}, {where})"
                if values["note"]:
                    text += f": {values['note']}"
            else:
                text = f"Taktisches Zeichen gesetzt: {title} ({where})"
            self.incidents._log(connection, incident_id, actor, "map", text)
        return self.get(incident_id, mark_id)

    def update(self, user: dict, incident_id: int, mark_id: int, *, label: str | None = None,
               note: str | None = None, latitude=None, longitude=None) -> dict:
        IncidentMap(self.incidents).require_editable(user, incident_id)
        current = self.get(incident_id, mark_id)
        values: dict = {}
        if label is not None:
            values["label"] = _text(label, 60)
        if note is not None:
            values["note"] = str(note).strip()[:300]
        if latitude is not None or longitude is not None:
            values["latitude"], values["longitude"] = _coordinate(latitude, longitude)
        changed = {key: value for key, value in values.items() if value != current[key]}
        if not changed:
            return current
        actor = display_name(user)
        changed.update(updated_by=actor, updated_at=iso(local_now()))
        with self.incidents._lock, self._engine.begin() as connection:
            connection.execute(update(incident_marks).where(incident_marks.c.id == mark_id).values(**changed))
            IncidentMap.bump(connection, incident_id)
            notes = []
            if "label" in changed:
                notes.append(f"Bezeichnung „{changed['label']}“")
            if "note" in changed:
                notes.append(f"Notiz „{changed['note']}“" if changed["note"] else "Notiz entfernt")
            if "latitude" in changed:
                notes.append("verschoben")
            self.incidents._log(connection, incident_id, actor, "map",
                                f"{current['title']}: " + ", ".join(notes))
        return self.get(incident_id, mark_id)

    def delete(self, user: dict, incident_id: int, mark_id: int) -> None:
        IncidentMap(self.incidents).require_editable(user, incident_id)
        current = self.get(incident_id, mark_id)
        with self.incidents._lock, self._engine.begin() as connection:
            connection.execute(delete(incident_marks).where(incident_marks.c.id == mark_id))
            IncidentMap.bump(connection, incident_id)
            self.incidents._log(connection, incident_id, display_name(user), "map",
                                f"{current['title']} gelöscht")


def finding_notice(incident: dict, mark: dict):
    """Push-Meldung zu einem neuen Fund (an alle, die den Einsatz sehen)."""

    from open_bos_stream.notifications.monitor import Notice

    kind = "Übung" if incident.get("exercise") else "Einsatz"
    title = incident.get("keyword") or incident.get("title") or kind
    body = mark["title"] + (f": {mark['note']}" if mark.get("note") else "")
    return Notice(
        event="incident_finding",
        subject=f"Fund · {kind} {incident['code']} · {title}"[:120],
        body=f"{body} ({mark['origin_label']}, {mark['created_by']})"[:300],
        incident_id=incident["id"],
        url="/#map",
    )
