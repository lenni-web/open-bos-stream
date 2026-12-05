"""Browserkompatibler Wiedergabe-Cache für Aufnahmen."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable

# Diese Formate spielen alle gängigen Browser direkt aus dem Original ab.
BROWSER_PIXEL_FORMATS = {"yuv420p", "yuvj420p"}

logger = logging.getLogger(__name__)


class PlaybackPreparationError(RuntimeError):
    pass


class RecordingPlaybackCache:
    def __init__(
        self,
        directory: Path,
        *,
        has_capacity: Callable[[], bool] | None = None,
    ) -> None:
        self._directory = directory / ".playback-cache"
        # Schützt nur die Verwaltungsdaten und wird nie während einer
        # Umwandlung gehalten, damit Löschen und Aufnahmen nicht warten.
        self._lock = threading.Lock()
        self._source_locks: dict[str, threading.Lock] = {}
        self._processes: dict[str, subprocess.Popen] = {}
        self._cancelled: set[str] = set()
        self._pending: dict[str, Future] = {}
        # Aufnahmen, die Browser direkt abspielen (Name, Größe, Zeitstempel):
        # beim Nachholen nicht jedes Mal erneut mit ffprobe prüfen.
        self._direct: set[tuple[str, int, int]] = set()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False
        self._has_capacity = has_capacity

    # -----------------------------------------------------
    # Vorbereitung im Hintergrund
    # -----------------------------------------------------

    def schedule(self, source: Path) -> Future | None:
        """Wiedergabekopie nach Aufnahmeende im Hintergrund erzeugen.

        Die Aufnahmen werden nacheinander verarbeitet, damit Livebetrieb und
        laufende Aufnahmen genügend Rechenleistung behalten.
        """

        with self._lock:
            if self._closed:
                return None
            pending = self._pending.get(source.name)
            if pending is not None and not pending.done():
                return pending
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1,
                    thread_name_prefix="open-bos-playback",
                )
            future = self._executor.submit(self._prepare_in_background, source)
            self._pending[source.name] = future
            return future

    def schedule_missing(
        self,
        directory: Path,
        *,
        max_age: float | None = None,
    ) -> int:
        """Fehlende Wiedergabekopien nachholen, neueste Aufnahmen zuerst.

        Für Aufnahmen, deren Umwandlung nach Aufnahmeende abgebrochen oder
        übersprungen wurde (Neustart, Update, Speicher knapp). Laufende
        Aufnahmen schreiben in ``.name.mp4.part`` und fallen nicht darunter.
        Liefert die Zahl der eingeplanten Aufnahmen.
        """

        now = time.time()
        candidates = []
        for source in directory.glob("*.mp4"):
            try:
                stat = source.stat()
            except OSError:
                continue
            if max_age is not None and now - stat.st_mtime > max_age:
                continue
            candidates.append((stat.st_mtime, source))
        scheduled = 0
        for _, source in sorted(candidates, reverse=True):
            try:
                if self._key(source) in self._direct:
                    continue
                if self.copy_path(source).exists():
                    continue
            except OSError:
                continue
            if self.schedule(source) is not None:
                scheduled += 1
        return scheduled

    @staticmethod
    def _key(source: Path) -> tuple[str, int, int]:
        stat = source.stat()
        return source.name, stat.st_size, stat.st_mtime_ns

    def copy_path(self, source: Path) -> Path:
        """Pfad der Wiedergabekopie zum aktuellen Stand der Aufnahme."""

        stat = source.stat()
        return self._directory / (
            f"{source.stem}-{stat.st_size}-{stat.st_mtime_ns}.mp4"
        )

    def _prepare_in_background(self, source: Path) -> None:
        try:
            if not source.exists():
                return
            if not self.needs_conversion(source):
                self._direct.add(self._key(source))
                return
            if self._has_capacity is not None and not self._has_capacity():
                logger.warning(
                    "Speicher knapp: Wiedergabekopie für %s entsteht erst "
                    "beim Abspielen.",
                    source.name,
                )
                return
            self.prepare(source, background=True)
            logger.info("Wiedergabekopie für %s vorbereitet.", source.name)
        except Exception as exc:
            logger.warning("Aufnahme %s nicht aufbereitet: %s", source.name, exc)

    @staticmethod
    def needs_conversion(source: Path) -> bool:
        """False, wenn Browser das Original direkt abspielen können."""

        try:
            result = subprocess.run(
                [
                    "ffprobe",
                    "-v", "error",
                    "-show_entries", "stream=codec_type,codec_name,pix_fmt",
                    "-of", "json",
                    str(source),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            streams = json.loads(result.stdout)["streams"]
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
            return True

        def first(kind: str) -> dict | None:
            return next(
                (item for item in streams if item.get("codec_type") == kind),
                None,
            )

        video = first("video")
        audio = first("audio")
        if video is None:
            return True
        return not (
            video.get("codec_name") == "h264"
            and video.get("pix_fmt") in BROWSER_PIXEL_FORMATS
            and (audio is None or audio.get("codec_name") == "aac")
        )

    def close(self) -> None:
        """Beim Beenden: Warteschlange verwerfen, Umwandlungen abbrechen."""

        with self._lock:
            self._closed = True
            if self._executor is not None:
                self._executor.shutdown(wait=False, cancel_futures=True)
            for name in list(self._processes):
                self._cancel_locked(name)

    # -----------------------------------------------------
    # Wiedergabekopien
    # -----------------------------------------------------

    def prepare(self, source: Path, *, background: bool = False) -> Path:
        target = self.copy_path(source)
        with self._lock:
            source_lock = self._source_locks.setdefault(
                source.name, threading.Lock()
            )
        # Wer dieselbe Aufnahme gerade abspielen will, wartet auf die bereits
        # laufende Umwandlung, statt eine zweite zu starten.
        with source_lock:
            self._directory.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.stat().st_size > 0:
                # Zuletzt genutzte Kopien bleiben bei der Bereinigung länger.
                target.touch(exist_ok=True)
                return target
            temporary = target.with_suffix(".part")
            command = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel", "error",
                "-nostdin",
                "-y",
                "-i", str(source),
                "-map", "0:v:0",
                "-map", "0:a:0?",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-movflags", "+faststart",
                "-f", "mp4",
                str(temporary),
            ]
            # Im Hintergrund hat der Livebetrieb Vorrang.
            if background and shutil.which("nice"):
                command = ["nice", "-n", "10", *command]
            returncode, error = self._convert(source, command)
            with self._lock:
                cancelled = source.name in self._cancelled
                self._cancelled.discard(source.name)
            if (
                cancelled
                or returncode != 0
                or not temporary.exists()
                or not source.exists()
            ):
                temporary.unlink(missing_ok=True)
                raise PlaybackPreparationError(
                    error.strip()
                    or "FFmpeg konnte die Aufnahme nicht konvertieren."
                )
            temporary.replace(target)
            self._remove_stale(source, keep=target)
            return target

    def _convert(self, source: Path, command: list[str]) -> tuple[int, str]:
        with self._lock:
            if self._closed:
                return 1, "Die Anwendung wird beendet."
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            self._processes[source.name] = process
        try:
            _, error = process.communicate()
        finally:
            with self._lock:
                self._processes.pop(source.name, None)
        return process.returncode, error or ""

    def _cancel_locked(self, name: str) -> None:
        process = self._processes.get(name)
        if process is not None:
            self._cancelled.add(name)
            process.terminate()

    def remove(self, source: Path) -> None:
        with self._lock:
            self._cancel_locked(source.name)
        if not self._directory.exists():
            return
        for pattern in (f"{source.stem}-*.mp4", f"{source.stem}-*.part"):
            for item in self._directory.glob(pattern):
                item.unlink(missing_ok=True)

    def entries(self) -> list[Path]:
        """Fertige Wiedergabekopien, die am längsten ungenutzte zuerst."""

        if not self._directory.exists():
            return []
        files = []
        for item in self._directory.glob("*.mp4"):
            try:
                files.append((item.stat().st_mtime, item))
            except OSError:
                continue
        return [item for _, item in sorted(files)]

    def size(self) -> tuple[int, int]:
        """Anzahl und Gesamtgröße der Wiedergabekopien."""

        count = 0
        total = 0
        for item in self.entries():
            try:
                total += item.stat().st_size
            except OSError:
                continue
            count += 1
        return count, total

    def _remove_stale(self, source: Path, *, keep: Path) -> None:
        for item in self._directory.glob(f"{source.stem}-*.mp4"):
            if item != keep:
                item.unlink(missing_ok=True)
