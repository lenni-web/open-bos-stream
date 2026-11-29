"""Ansicht eines anderen Kontos oder einer Rolle simulieren (nur Superadmins).

Zum Prüfen der Rechte: Ein signiertes Cookie neben der Sitzung ersetzt je
Anfrage die Kontodaten. Während der Simulation ist nur Lesen erlaubt, damit
nichts im Namen anderer entsteht. Das Cookie gilt nur zusammen mit der
Sitzung des Superadmins, der die Simulation gestartet hat.
"""

from __future__ import annotations

import re
import time

from open_bos_stream.auth.permissions import is_superadmin

COOKIE_NAME = "open_bos_simulation"
PURPOSE = "simulation"
SECONDS = 30 * 60
# Länger als die Simulation: Eine abgelaufene wird so noch erkannt und eine
# noch offene Seite handelt nicht unbemerkt mit den Superadmin-Rechten.
COOKIE_SECONDS = 12 * 60 * 60
# Kein gültiger Benutzername, trifft daher nie ein echtes Konto.
ROLE_USERNAME = "simulation:rolle"
MEDIA_SUBJECT = "simulation:media"

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# Anmelden, Abmelden, Beenden; dazu das Vollbild, das nur das Bild liefert.
ALLOWED_WRITES = re.compile(
    r"^/auth/(login|logout|simulation)$"
    r"|^/dashboard/sources/[^/]+/fullscreen(/[^/]+)?$"
)
BLOCKED_MESSAGE = "In der Simulation ist nur Ansehen möglich. Es wurde nichts geändert."
ENDED_MESSAGE = (
    "Die Simulation ist beendet. Es wurde nichts geändert – bitte die Seite neu laden."
)


class SimulationError(ValueError):
    pass


def write_allowed(method: str, path: str) -> bool:
    return method in SAFE_METHODS or bool(ALLOWED_WRITES.match(path))


def target_user(auth, target: dict) -> dict:
    """Sitzungsdaten des simulierten Kontos bzw. der simulierten Rolle."""

    org = auth.ready()
    if target.get("user_id"):
        stored = org.user_by_id(int(target["user_id"]))
        if stored is None or not stored.get("active", True):
            raise SimulationError("Dieses Konto gibt es nicht oder es ist deaktiviert.")
        if stored.get("platform_admin"):
            raise SimulationError("Superadmins lassen sich nicht simulieren.")
        user = auth.session_user_for(stored["id"])
        label = user["display_name"]
        memberships = org.memberships(stored["id"])
    else:
        role = org.role(str(target.get("role") or ""))
        organization = org.organization(int(target.get("organization_id") or 0))
        if role is None or organization is None:
            raise SimulationError("Rolle oder Organisation wurde nicht gefunden.")
        kind = role.get("organization_kind")
        if kind and kind != organization["kind"]:
            raise SimulationError("Diese Rolle gibt es bei dieser Organisation nicht.")
        label = f"{role['name']} · {organization['short_name'] or organization['name']}"
        memberships = [
            {"user_id": 0, "organization_id": organization["id"], "role": role["key"]}
        ]
        user = auth.assumed_user(ROLE_USERNAME, label, memberships)
    return user | {
        "simulation": {"label": label, "target": target},
        "simulated_memberships": memberships,
    }


def create_cookie(auth, admin: dict, target: dict) -> str:
    return auth._sign({
        "use": PURPOSE,
        "by": admin["username"],
        "target": target,
        "exp": int(time.time()) + COOKIE_SECONDS,
        "until": int(time.time()) + SECONDS,
    })


def resolve(auth, admin: dict | None, token: str) -> dict | None:
    """Simulierte Sitzung, oder None, wenn die Simulation nicht (mehr) gilt."""

    payload = auth._verified_payload(token)
    if (
        not payload
        or payload.get("use") != PURPOSE
        or not is_superadmin(admin)
        or payload.get("by") != admin["username"]
        or int(payload.get("until", 0)) <= time.time()
    ):
        return None
    try:
        user = target_user(auth, payload["target"])
    except (SimulationError, KeyError, TypeError, ValueError):
        return None
    user["simulation"]["until"] = int(payload["until"])
    return user


def media_token(auth, user: dict) -> str:
    """Medien-Ausweis für die Livebilder; endet mit der Simulation."""

    simulation = user["simulation"]
    return auth._sign({
        "sub": MEDIA_SUBJECT,
        "use": "media",
        "target": simulation["target"],
        "exp": simulation.get("until") or int(time.time()) + SECONDS,
    })
