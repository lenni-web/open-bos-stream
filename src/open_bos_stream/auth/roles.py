"""Rollenprüfung pro Endpunkt.

Jeder Endpunkt deklariert seine Mindestrolle als FastAPI-Abhängigkeit, am
Router oder an der Route. Ein Test stellt sicher, dass keine Route ohne
diese Angabe existiert; neue Endpunkte sind dadurch nie versehentlich offen.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from open_bos_stream.auth.permissions import (
    MANAGE,
    MODULES,
    OPERATE,
    VIEW,
    anywhere,
    capture_orgs,
    has_server,
)
from open_bos_stream.auth.service import ROLE_LEVEL


ROLE_MESSAGES = {
    "guest": "Anmeldung erforderlich.",
    "viewer": "Anmeldung erforderlich.",
    "superadmin": "Diese Aktion ist Superadmins vorbehalten.",
}


def _check(request: Request, minimum: str, granted, message: str) -> dict:
    user = getattr(request.state, "user", None)
    if not user or not granted(user):
        raise HTTPException(status_code=401 if not user else 403, detail=message)
    return user


def _role_dependency(minimum: str):
    def dependency(request: Request) -> dict:
        return _check(
            request, minimum,
            lambda user: ROLE_LEVEL.get(user.get("role"), -1) >= ROLE_LEVEL[minimum],
            ROLE_MESSAGES[minimum],
        )

    dependency.minimum_role = minimum
    dependency.__name__ = f"require_{minimum}"
    return dependency


def _named(dependency, name: str):
    dependency.minimum_role = name
    dependency.__name__ = f"require_{name.replace(':', '_').replace('|', '_or_')}"
    return Depends(dependency)


def need(*requirements: tuple[str, int]):
    """Das Modul in der Stufe irgendwo (eine der Angaben genügt).

    Ob es für das betroffene Objekt gilt, prüft der Handler bzw. Dienst.
    """

    wanted = " oder ".join(
        f"{MODULES[module]['label']} ({ {VIEW: 'Ansehen', OPERATE: 'Bedienen', MANAGE: 'Verwalten'}[level]})"
        for module, level in requirements
    )

    def dependency(request: Request) -> dict:
        return _check(
            request, "module",
            lambda user: any(anywhere(user, module, level) for module, level in requirements),
            f"Dafür fehlt das Recht {wanted}.",
        )

    return _named(dependency, "|".join(f"{module}:{level}" for module, level in requirements))


def _capture_dependency(request: Request) -> dict:
    return _check(
        request, "capture",
        lambda user: capture_orgs(user) is None or bool(capture_orgs(user)),
        "Dafür fehlt das Recht, Aufnahmen und Snapshots auszulösen.",
    )


def _server_dependency(request: Request) -> dict:
    return _check(
        request, "server", has_server,
        "Diese Einstellung gilt für den ganzen Server und ist Kreis-Admins vorbehalten.",
    )


def _public_dependency() -> None:
    """Ausdrücklich öffentlicher Endpunkt (eigene Prüfung im Handler)."""


_public_dependency.minimum_role = "public"

GUEST = Depends(_role_dependency("guest"))
VIEWER = Depends(_role_dependency("viewer"))
SUPERADMIN = Depends(_role_dependency("superadmin"))
SERVER_ADMIN = _named(_server_dependency, "server")
CAPTURE = _named(_capture_dependency, "capture")
PUBLIC = Depends(_public_dependency)


def route_roles(route) -> list[str]:
    """Deklarierte Rollen einer Route (für Tests und Diagnose)."""

    return [
        dependency.call.minimum_role
        for dependency in route.dependant.dependencies
        if hasattr(dependency.call, "minimum_role")
    ]
