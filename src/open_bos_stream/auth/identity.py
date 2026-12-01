"""Wie eine angemeldete Person in Protokollen und Dokumenten heißt.

Zwei Varianten mit Absicht:

- ``audit_name``: der Benutzername. Stabil und eindeutig, daher für das
  Audit-Protokoll der Organisationen und das Ereignisprotokoll des Servers.
- ``display_name``: der Anzeigename (ersatzweise der Benutzername). Für
  Texte, die Menschen lesen: Einsatztagebuch, Ausdruck, Export.
"""

from __future__ import annotations


def audit_name(user: dict) -> str:
    return user.get("username", "")


def display_name(user: dict) -> str:
    return user.get("display_name") or user["username"]
