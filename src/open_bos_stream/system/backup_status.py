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
    external = _external(data.get("external"), now or datetime.now().astimezone())
    broken = [item for item in external if not item["ok"]]
    message = data.get("message")
    if state == "ok" and broken:
        state = "external"
        message = f"Kopie nach „{broken[0]['name']}“: {broken[0]['message']}"
    return {
        "state": state,
        # Ohne jede Sicherung (z. B. Entwicklungsrechner) wird nicht gemeldet.
        "problem": state in ("failed", "stale", "external"),
        **{key: data.get(key) for key in (
            "last_success", "last_attempt", "file", "size", "target", "with_media",
        )},
        "message": message,
        "external": external,
    }


def _external(entries, now: datetime) -> list[dict]:
    """Externe Ziele; auch eine alte Kopie zählt als nicht in Ordnung."""

    result = []
    for item in entries if isinstance(entries, list) else []:
        if not isinstance(item, dict):
            continue
        ok, message = item.get("ok") is True, str(item.get("message") or "")
        if ok:
            try:
                ok = now - datetime.fromisoformat(item["last_success"]) <= STALE_AFTER
            except (KeyError, TypeError, ValueError):
                ok = False
            if not ok:
                message = "Die letzte Kopie ist älter als zwei Tage."
        result.append({
            "name": str(item.get("name") or ""), "kind": item.get("kind"), "ok": ok,
            "message": message, "last_success": item.get("last_success"),
        })
    return result
