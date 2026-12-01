"""Verlauf von CPU und Arbeitsspeicher der letzten Stunde.

Nur im Arbeitsspeicher: Nach einem Neustart beginnt der Verlauf leer. Die
CPU-Auslastung wird aus eigenen Differenzen der CPU-Zeiten berechnet, damit
die Messung nicht mit ``psutil.cpu_percent`` der Statusabfrage kollidiert
(dessen Vergleichswert ist prozessweit geteilt).
"""

from __future__ import annotations

import threading
import time
from collections import deque

import psutil

WINDOW_SECONDS = 3600
INTERVAL_SECONDS = 10


def _cpu_times() -> tuple[float, float]:
    """(gesamt, untätig) in Sekunden seit Systemstart."""

    times = psutil.cpu_times()
    idle = times.idle + getattr(times, "iowait", 0.0)
    return sum(times), idle


def _ram_percent() -> float:
    return psutil.virtual_memory().percent


class LoadHistory:
    def __init__(
        self,
        *,
        window: int = WINDOW_SECONDS,
        interval: int = INTERVAL_SECONDS,
        clock=time.time,
        cpu_reader=_cpu_times,
        ram_reader=_ram_percent,
    ) -> None:
        self.window = window
        self.interval = interval
        self._clock = clock
        self._cpu_reader = cpu_reader
        self._ram_reader = ram_reader
        self._previous: tuple[float, float] | None = None
        self._samples: deque[tuple[float, float, float]] = deque()
        self._lock = threading.Lock()

    def sample(self) -> None:
        """Einen Messpunkt aufnehmen; der erste Aufruf setzt nur den Vergleichswert."""

        total, idle = self._cpu_reader()
        ram = float(self._ram_reader())
        now = self._clock()
        with self._lock:
            previous = self._previous
            self._previous = (total, idle)
            if previous is None:
                return
            delta_total = total - previous[0]
            if delta_total <= 0:
                return
            busy = delta_total - (idle - previous[1])
            cpu = min(100.0, max(0.0, busy / delta_total * 100))
            self._samples.append((now, round(cpu, 1), round(ram, 1)))
            while self._samples and now - self._samples[0][0] > self.window:
                self._samples.popleft()

    def snapshot(self) -> dict:
        now = self._clock()
        with self._lock:
            samples = [
                [round(at), cpu, ram]
                for at, cpu, ram in self._samples
                if now - at <= self.window
            ]
        return {
            "window": self.window,
            "interval": self.interval,
            "now": round(now),
            "samples": samples,
        }
