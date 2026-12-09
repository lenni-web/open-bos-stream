"""Regeln für auffällige Drohnenakkus (ohne Datenbank, ohne Netzwerk).

Zwei Arten von Hinweisen:

- **Zustand** (``cycles``, ``storage``): ergibt sich aus den zuletzt
  gemeldeten Werten und verschwindet von selbst, wenn sie wieder passen.
- **Ereignis** (``hot``, ``cold``, ``deep``): ist einmal vorgekommen und
  bleibt stehen, bis ein Admin der Wehr den Akku geprüft und die Hinweise
  zurückgesetzt hat.

Die Grenzwerte sind bewusst vorsichtig gewählt; maßgeblich bleiben die
Angaben des Herstellers für den jeweiligen Akku.
"""

from __future__ import annotations

CYCLES_WARN = 200
STORAGE_DAYS_WARN = 10
HOT_CELSIUS = 60.0
# Beim Start (erste Minute des Flugs) kälter als das: vorwärmen.
COLD_CELSIUS = 15.0
COLD_WINDOW_SECONDS = 60
# So tief entladen gelandet: Tiefentladung.
DEEP_PERCENT = 10

WARNINGS = {
    "cycles": f"Mehr als {CYCLES_WARN} Ladezyklen – Kapazität prüfen, ggf. aussondern",
    "storage": f"Über {STORAGE_DAYS_WARN} Tage voll geladen gelagert – auf Lagerspannung entladen",
    "hot": f"Über {HOT_CELSIUS:.0f} °C im Flug gemessen – auf Verformung prüfen",
    "cold": f"Unter {COLD_CELSIUS:.0f} °C gestartet – vor dem Flug vorwärmen",
    "deep": f"Mit weniger als {DEEP_PERCENT} % gelandet (Tiefentladung)",
}
STATE_WARNINGS = ("cycles", "storage")
EVENT_WARNINGS = ("hot", "cold", "deep")


def state_warnings(cycles: int | None, high_voltage_days: int | None) -> set[str]:
    result = set()
    if cycles is not None and cycles >= CYCLES_WARN:
        result.add("cycles")
    if high_voltage_days is not None and high_voltage_days >= STORAGE_DAYS_WARN:
        result.add("storage")
    return result


def flight_events(temperature: float | None, seconds_in_flight: float | None) -> set[str]:
    """Ereignisse aus einer Messung während des Flugs."""

    result = set()
    if temperature is None:
        return result
    if temperature >= HOT_CELSIUS:
        result.add("hot")
    if seconds_in_flight is not None and seconds_in_flight <= COLD_WINDOW_SECONDS \
            and temperature < COLD_CELSIUS:
        result.add("cold")
    return result


def landing_events(percent: int | None) -> set[str]:
    return {"deep"} if percent is not None and percent < DEEP_PERCENT else set()


def ordered(keys) -> list[str]:
    """Hinweise in fester Reihenfolge (wie ``WARNINGS``)."""

    return [key for key in WARNINGS if key in set(keys)]


def describe(keys) -> list[dict]:
    return [{"key": key, "text": WARNINGS[key]} for key in ordered(keys)]
