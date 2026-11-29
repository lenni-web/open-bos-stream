"""Rechte: Module, Stufen, Häkchen und die zentrale Prüfung.

Eine Rolle legt je Modul eine Stufe fest und kann einzelne Häkchen setzen.
Module, Stufen und Häkchen stehen hier im Code, die Rollen selbst in der
Datenbank. Rechte vererben sich im Organisationsbaum nach unten und
addieren sich über mehrere Rollen.

Eine Sitzung aus der Datenbank trägt in ``rights`` je Modul die
Organisationen, in denen Ansehen, Bedienen und Verwalten gilt. Vereinfachte
Angaben ohne ``rights`` (lokales Display, interne Aufrufe) erhalten die
Rechte der mitgelieferten Rolle in allen Organisationen.

Gast und Superadmin sind fest: Gäste haben hier keine Rechte (sie werden
über ihren Gastlink geprüft), Superadmins alle.
"""

from __future__ import annotations

NONE, VIEW, OPERATE, MANAGE = 0, 1, 2, 3
LEVEL_NAMES = {NONE: "Kein Zugriff", VIEW: "Ansehen", OPERATE: "Bedienen", MANAGE: "Verwalten"}

# Modul → Name und, je wählbarer Stufe, was sie erlaubt.
MODULES: dict[str, dict] = {
    "incidents": {"label": "Einsätze", "levels": {
        VIEW: "ansehen, exportieren, Standort teilen",
        OPERATE: "anlegen, bearbeiten, Einsatzkarte",
        MANAGE: "abschließen, löschen, Führung abgeben",
    }},
    "checklists": {"label": "Checklisten", "levels": {
        VIEW: "ansehen",
        OPERATE: "anlegen und ausfüllen",
        MANAGE: "abgeschlossene Listen wieder öffnen",
    }},
    "library": {"label": "Vorlagen und Dokumente", "levels": {
        VIEW: "ansehen",
        OPERATE: "pflegen",
    }},
    "live": {"label": "Livebilder", "levels": {
        VIEW: "ansehen",
    }},
    "media": {"label": "Aufnahmen", "levels": {
        VIEW: "ansehen und laden",
        OPERATE: "„Behalten“ setzen",
        MANAGE: "löschen",
    }},
    "guestlinks": {"label": "Gastlinks", "levels": {
        OPERATE: "anlegen und sperren",
    }},
    "drones": {"label": "Drohnen und Geräte", "levels": {
        VIEW: "ansehen",
        OPERATE: "Einsätzen zuordnen, DJI-Anmeldung, Livebild starten",
        MANAGE: "einrichten und zuordnen",
    }},
    "organization": {"label": "Organisation", "levels": {
        VIEW: "ansehen",
        MANAGE: "ändern und Untereinheiten anlegen",
    }},
    "users": {"label": "Benutzer", "levels": {
        MANAGE: "Konten und Rollen verwalten",
    }},
}

FLAGS: dict[str, dict] = {
    "capture": {
        "label": "Aufnahme und Snapshot auslösen",
        "hint": "Nur für Drohnen der eigenen Organisation.",
    },
    "server": {
        "label": "Server-Einstellungen",
        "hint": "Wirkt nur bei Vergabe in der obersten Organisation; "
                "umfasst auch Drohnen ohne Wehr und Dateien ohne erkennbare Drohne.",
    },
}


def _template(name: str, position: int, *, kind: str | None = None, flags=(), **levels) -> dict:
    return {
        "name": name,
        "organization_kind": kind,
        "position": position,
        "permissions": {**levels, **{flag: 1 for flag in flags}},
    }


_ADMIN_LEVELS = {
    "incidents": MANAGE, "checklists": MANAGE, "library": OPERATE, "live": VIEW,
    "media": MANAGE, "guestlinks": OPERATE, "drones": MANAGE,
    "organization": MANAGE, "users": MANAGE,
}

# Mitgelieferte Rollen (Anfangsstand der Datenbank). Sie lassen sich ändern,
# aber nicht löschen.
TEMPLATES: dict[str, dict] = {
    "viewer": _template(
        "Zuschauer", 1,
        incidents=VIEW, checklists=VIEW, library=VIEW, live=VIEW, drones=VIEW,
        organization=VIEW,
    ),
    "operator": _template(
        "Drohnenteam", 2, flags=("capture",),
        incidents=OPERATE, checklists=OPERATE, library=OPERATE, live=VIEW,
        media=OPERATE, guestlinks=OPERATE, drones=OPERATE, organization=VIEW,
    ),
    "admin": _template("Wehr-Admin", 3, flags=("capture", "server"), **_ADMIN_LEVELS),
    "ortsbrandmeister": _template(
        "Ortsbrandmeister", 4, kind="ortsfeuerwehr", flags=("capture",), **_ADMIN_LEVELS
    ),
}


def clean_permissions(permissions: dict) -> dict:
    """Nur bekannte Module mit wählbarer Stufe und bekannte Häkchen."""

    result: dict[str, int] = {}
    for key, value in (permissions or {}).items():
        level = int(value or 0)
        if not level:
            continue
        if key in FLAGS:
            result[key] = 1
        elif key in MODULES and level in MODULES[key]["levels"]:
            result[key] = level
        else:
            raise ValueError(f"Unbekanntes Recht: {key} = {value}")
    return result


# ----------------------------------------------------------------------
# Prüfung
# ----------------------------------------------------------------------


def is_guest(user: dict | None) -> bool:
    return bool(user) and user.get("role") == "guest"


def is_superadmin(user: dict | None) -> bool:
    if not user or is_guest(user):
        return False
    return bool(user.get("platform_admin")) or user.get("role") == "superadmin"


def _simple(user: dict) -> dict:
    """Rechte vereinfachter Angaben ohne Organisationsdaten."""

    return TEMPLATES.get(user.get("role"), {}).get("permissions", {})


def allowed_orgs(user: dict | None, module: str, level: int = VIEW) -> set[int] | None:
    """Organisationen, in denen die Stufe gilt; None bedeutet: alle."""

    if not user or is_guest(user):
        return set()
    if is_superadmin(user):
        return None
    if "rights" not in user:
        return None if _simple(user).get(module, NONE) >= level else set()
    levels = user["rights"].get(module)
    return set(levels[level - 1]) if levels else set()


def may(user: dict | None, module: str, level: int, organization_id: int | None) -> bool:
    """Darf dieses Konto das in dieser Organisation?

    Objekte ohne Organisation (Drohnen ohne Wehr) gehören zum Server.
    """

    allowed = allowed_orgs(user, module, level)
    if allowed is None:
        return True
    if organization_id is None:
        return has_server(user)
    return organization_id in allowed


def may_any(user: dict | None, module: str, level: int, organization_ids) -> bool:
    """Gilt die Stufe in mindestens einer der Organisationen?"""

    allowed = allowed_orgs(user, module, level)
    return allowed is None or bool(allowed & set(organization_ids))


def anywhere(user: dict | None, module: str, level: int = VIEW) -> bool:
    """Gilt die Stufe überhaupt irgendwo? Grundlage für Seiten und Routen."""

    allowed = allowed_orgs(user, module, level)
    return allowed is None or bool(allowed)


def capture_orgs(user: dict | None) -> set[int] | None:
    if not user or is_guest(user):
        return set()
    if is_superadmin(user):
        return None
    if "rights" not in user:
        return None if _simple(user).get("capture") else set()
    return set(user.get("capture_orgs") or ())


def has_server(user: dict | None) -> bool:
    """Server-Einstellungen (Kreis-Admin) oder Superadmin."""

    if not user or is_guest(user):
        return False
    if is_superadmin(user):
        return True
    if "rights" not in user:
        return bool(user.get("server_admin") or _simple(user).get("server"))
    return bool(user.get("server_admin"))


def public_user(user: dict | None) -> dict | None:
    """Sitzungsangaben für den Browser, ohne die internen Rechtemengen."""

    if user is None:
        return None
    return {key: value for key, value in user.items() if key not in ("rights", "capture_orgs", "simulated_memberships")}
