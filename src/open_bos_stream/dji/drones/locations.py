"""Standorte von Personen im Einsatz (nur im Speicher, ohne Spur).

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

from datetime import datetime, timedelta


from open_bos_stream.auth.identity import display_name
from open_bos_stream.incidents.service import (
    IncidentError,
)

from open_bos_stream.dji.drones.base import (
    PERSON_SECONDS,
    stamp,
)

class DroneLocations:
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
