"""Stand der Datensicherung für Systemseite und Benachrichtigung.

Gesichert wird außerhalb der Anwendung (scripts/open-bos-backup.py, läuft als
root); sie legt ``backup_status.json`` neben die Konfiguration.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path


STALE_AFTER = timedelta(hours=48)


def status_path() -> Path:
    stream = Path(os.environ.get("OPEN_BOS_STREAM_CONFIG", "config/stream.yaml"))
    return stream.with_name("backup_status.json")


def backup_health(path: Path | None = None, now: datetime | None = None) -> dict:
    try:
        data = json.loads((path or status_path()).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    last = data.get("last_success")
    try:
        moment = datetime.fromisoformat(last) if last else None
        age = (now or datetime.now().astimezone()) - moment if moment else None
    except (TypeError, ValueError):
        age = None
    if not data:
        state = "never"
    elif data.get("ok") is False:
        state = "failed"
    elif age is None or age > STALE_AFTER:
        state = "stale"
    else:
        state = "ok"
    return {
        "state": state,
        # Ohne jede Sicherung (z. B. Entwicklungsrechner) wird nicht gemeldet.
        "problem": state in ("failed", "stale"),
        **{key: data.get(key) for key in (
            "last_success", "last_attempt", "message", "file", "size", "target", "with_media",
        )},
    }
