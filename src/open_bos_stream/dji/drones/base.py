"""Gemeinsame Grenzwerte und Zeithilfen des Drohnendienstes."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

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
