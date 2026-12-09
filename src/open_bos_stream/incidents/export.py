"""Einsatzpaket: alle Unterlagen eines Einsatzes als ZIP für die Ablage.

Das Archiv entsteht beim Herunterladen, ohne Zwischendatei auf dem Server.
Aufnahmen und Snapshots liegen unverändert darin (nicht erneut komprimiert);
``pruefsummen.sha256`` nennt den SHA-256 jeder Datei.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from open_bos_stream.incidents.service import IncidentError, parse_time


logger = logging.getLogger(__name__)
CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Entry:
    """Eine Datei im Paket: entweder von der Platte oder erzeugter Text."""

    name: str
    path: Path | None = None
    text: Iterable[str] | None = None


class _Stream:
    """Ziel ohne ``seek``: sammelt, was zipfile schreibt, zum Weiterreichen."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []
        self.size = 0

    def write(self, data) -> int:
        self._parts.append(bytes(data))
        self.size += len(data)
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = b"".join(self._parts)
        self._parts, self.size = [], 0
        return data


def _chunks(entry: Entry, source) -> Iterator[bytes]:
    if source is not None:
        while block := source.read(CHUNK):
            yield block
        return
    for part in entry.text:
        yield part.encode("utf-8")


def stream_zip(folder: str, entries: list[Entry]) -> Iterator[bytes]:
    """ZIP stückweise erzeugen; am Ende Prüfsummen und fehlende Dateien."""

    stream = _Stream()
    checksums: list[str] = []
    missing: list[str] = []
    created = datetime.now()
    with zipfile.ZipFile(stream, "w", allowZip64=True) as archive:

        def add(entry: Entry, source=None, moment: datetime = created) -> Iterator[bytes]:
            info = zipfile.ZipInfo(f"{folder}/{entry.name}", moment.timetuple()[:6])
            info.compress_type = zipfile.ZIP_STORED if source else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            digest = hashlib.sha256()
            with archive.open(info, "w", force_zip64=True) as target:
                for block in _chunks(entry, source):
                    digest.update(block)
                    target.write(block)
                    if stream.size >= CHUNK:
                        yield stream.take()
            checksums.append(f"{digest.hexdigest()}  {entry.name}\n")
            yield stream.take()

        for entry in entries:
            if entry.path is None:
                yield from add(entry)
                continue
            try:
                # Inzwischen gelöscht (z. B. Speicherschutz): Rest trotzdem liefern.
                source = entry.path.open("rb")
                moment = datetime.fromtimestamp(entry.path.stat().st_mtime)
            except OSError:
                logger.warning("Einsatzpaket: %s nicht lesbar.", entry.name)
                missing.append(f"{entry.name}\n")
                continue
            with source:
                yield from add(entry, source, max(moment, datetime(1980, 1, 2)))
        if missing:
            yield from add(Entry("fehlende-dateien.txt", text=[
                "Diese Dateien waren beim Export nicht mehr lesbar:\n", *missing]))
        yield from add(Entry("pruefsummen.sha256", text=list(checksums)))
    yield stream.take()


def _cell(value) -> str:
    # Keine Formeln aus Freitexten in der Tabellenkalkulation.
    text = str(value or "")
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _time(value: str) -> str:
    try:
        return parse_time(value).strftime("%d.%m.%Y %H:%M:%S")
    except IncidentError:
        return value


def log_csv(entries: list[dict]) -> str:
    """Verlauf als Tabelle (Semikolon, für Excel)."""

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(("Zeit", "Eintrag", "von"))
    for entry in entries:
        writer.writerow((_time(entry["at"]), _cell(entry["text"]), _cell(entry["actor"])))
    return "﻿" + buffer.getvalue()


def map_geojson(incident: dict, items: list[dict], marks: list[dict] | None = None) -> str:
    """Einsatzort, Quadranten mit Status, Funde und taktische Zeichen."""

    features = []
    if incident.get("latitude") is not None and incident.get("longitude") is not None:
        features.append({
            "type": "Feature",
            "properties": {"name": "Einsatzort"},
            "geometry": {"type": "Point", "coordinates": [incident["longitude"], incident["latitude"]]},
        })
    for item in items:
        features.append({
            "type": "Feature",
            "properties": {
                key: item.get(key)
                for key in ("name", "status", "status_label", "assignee", "note", "updated_at", "updated_by")
            },
            "geometry": item["geometry"],
        })
    for mark in marks or []:
        features.append({
            "type": "Feature",
            "properties": {"name": mark["title"]} | {
                key: mark.get(key)
                for key in ("kind", "symbol", "label", "note", "origin", "created_at", "created_by")
            },
            "geometry": {"type": "Point", "coordinates": [mark["longitude"], mark["latitude"]]},
        })
    return json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2)
