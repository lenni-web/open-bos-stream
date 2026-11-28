"""Broker-Konten der Fernsteuerungen über das root-Hilfsprogramm."""

from __future__ import annotations

import logging
import re
import secrets
import subprocess


logger = logging.getLogger(__name__)

HELPER = "/usr/local/libexec/open-bos-stream/dji-account"
SERIAL = re.compile(r"^[A-Z0-9]{8,32}$")


class AccountError(RuntimeError):
    """Das Konto konnte nicht angelegt werden."""


def _run(action: str, serial: str, password: str = "") -> None:
    if not SERIAL.match(serial):
        raise AccountError("Unerwartete Seriennummer der Fernsteuerung.")
    try:
        subprocess.run(
            ["sudo", "-n", HELPER, action, serial],
            input=password + "\n" if password else "",
            text=True, capture_output=True, timeout=30, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # Ohne Ausgabe des Programms: Sie könnte Zugangsdaten enthalten.
        logger.error("Broker-Konto für %s: %s fehlgeschlagen (%s).", serial, action, type(exc).__name__)
        raise AccountError(
            "Das Broker-Konto konnte nicht eingerichtet werden. Bitte scripts/configure-dji.sh ausführen."
        ) from exc


def create(serial: str) -> str:
    """Konto anlegen bzw. Passwort erneuern; Rückgabe ist das neue Passwort."""

    password = secrets.token_urlsafe(24)
    _run("add", serial, password)
    return password


def remove(serial: str) -> None:
    _run("remove", serial)
