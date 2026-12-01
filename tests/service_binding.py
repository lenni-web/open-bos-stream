"""Den Container in Tests auf die Datenbank eines Test-AuthService umlenken.

Die Schnittstellen lesen ``org_service`` und ``incident_service`` bei jedem
Aufruf aus dem Container (``api/deps.py``); ``auth_service`` bleibt dasselbe
Objekt und bekommt die Dateien und die Datenbank des Testdienstes.
"""

from __future__ import annotations

from open_bos_stream.auth.service import AuthService
from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.core import container
from open_bos_stream.incidents.service import IncidentService

AUTH_FIELDS = ("org", "_ready", "users_file", "secret_file", "revoked_file", "_secret_cache")


def bind_auth(monkeypatch, auth: AuthService) -> IncidentService:
    real = container.auth_service
    for name in AUTH_FIELDS:
        monkeypatch.setattr(real, name, getattr(auth, name))
    incidents = IncidentService(auth.org)
    monkeypatch.setattr(real, "incidents", incidents)
    monkeypatch.setattr(container, "database", auth.org.db)
    monkeypatch.setattr(container, "org_service", auth.org)
    monkeypatch.setattr(container, "incident_service", incidents)
    monkeypatch.setattr(container, "checklist_service", ChecklistService(incidents))
    return incidents
