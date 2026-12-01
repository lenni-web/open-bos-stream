"""Zentrale Dateipfade der Anwendung.

Konfigurationsverzeichnis: der Ordner, in dem ``stream.yaml`` liegt. Er
folgt ``OPEN_BOS_STREAM_CONFIG``; ohne Variable gilt wie bisher
``config/stream.yaml`` relativ zum Arbeitsverzeichnis (Dienst:
``/opt/open-bos-stream``). Alle Dateien neben der Konfiguration (Datenbank,
Benutzer, Geheimnisse, Gastlinks, Ereignisprotokoll …) werden hier
abgeleitet, damit eine zweite Instanz mit eigener Variable nie still die
Daten einer anderen benutzt.

Die Pfade werden bei jedem Aufruf neu bestimmt, nicht beim Import: Tests
setzen die Variable vor dem Erzeugen der Dienste.

Templates und statische Dateien liegen im Paket selbst und hängen nicht vom
Arbeitsverzeichnis ab.
"""

from __future__ import annotations

import os
from pathlib import Path

CONFIG_ENV = "OPEN_BOS_STREAM_CONFIG"
DEFAULT_CONFIG_FILE = "config/stream.yaml"

PACKAGE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = PACKAGE_DIR / "static"
TEMPLATES_DIR = PACKAGE_DIR / "templates"


def config_file() -> Path:
    """Pfad der ``stream.yaml``."""

    return Path(os.environ.get(CONFIG_ENV) or DEFAULT_CONFIG_FILE)


def config_dir() -> Path:
    """Verzeichnis der Konfiguration und aller Dateien daneben."""

    return config_file().parent


def config_path(name: str) -> Path:
    """Datei bzw. Ordner neben ``stream.yaml``."""

    return config_dir() / name
