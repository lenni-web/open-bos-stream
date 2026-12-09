"""Wer darf was? Der Stand der Rechte je Rolle und Organisation.

Die Tests gehen ausschließlich über HTTP mit echten Konten. Sie halten das
Verhalten fest, damit der Umbau auf konfigurierbare Rollen nichts verschiebt:
Interna dürfen sich ändern, diese Erwartungen nicht (außer bei bewusst
geänderten Regeln).

Aufbau::

    Landkreis ─┬─ Samtgemeinde ── OF A   (am Einsatz beteiligt)
               ├─ OF B                   (führt den Einsatz)
               └─ OF C                   (unbeteiligt)

Zwei Teile:

* ``GATES``: je Route die Mindestrolle (ohne Ausführung der Aktion).
* ``RULES``: Routen, bei denen zusätzlich die Organisation zählt.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import fastapi.routing
import pytest

from open_bos_stream.incidents.service import IncidentService
from open_bos_stream.incidents.views import IncidentViews
from fastapi.responses import Response
from fastapi.testclient import TestClient
from sqlalchemy import insert, update

from open_bos_stream.auth.guest_links import GuestLinkStore
from open_bos_stream.auth.service import AuthService
from open_bos_stream.checklists.documents import DocumentStore
from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.core.event_log import ServerEventLog
from open_bos_stream.db.database import Database
from open_bos_stream.db.schema import dji_devices, incident_drones
from open_bos_stream.dji.live import LiveControl
from open_bos_stream.dji.service import DroneService
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.main import app
from tests.test_organizations import PASSWORD, build, source
from tests.service_binding import bind_auth


# ----------------------------------------------------------------------
# Personen
# ----------------------------------------------------------------------

# Kurzname → Konto. "gast" ist ein Gastlink auf die Drohne b1.
ACCOUNTS = {
    "zuschauer": "b-zuschauer",  # Zuschauer OF B
    "team": "b-team",            # Drohnenteam OF B
    "admin": "b-admin",          # Wehr-Admin OF B
    "obm": "b-obm",              # Ortsbrandmeister OF B
    "ateam": "a-team",           # Drohnenteam OF A
    "aadmin": "a-admin",         # Wehr-Admin OF A
    "sg": "sg-admin",            # Admin der Samtgemeinde über OF A
    "cadmin": "c-admin",         # Wehr-Admin OF C
    # Verschiedene Rollen je Wehr: Nur Zuschauer in OF B, mehr in OF C.
    "gteam": "gemischt-team",    # Drohnenteam OF C, Zuschauer OF B
    "gadmin": "gemischt-admin",  # Wehr-Admin OF C, Zuschauer OF B
    "kteam": "kreis-team",       # Drohnenteam im Landkreis
    "kreis": "kreis",            # Kreis-Admin
    "super": "betreiber",        # Superadmin
}
PERSONAS = ("anonym", "gast", *ACCOUNTS)


def who(*names: str) -> frozenset[str]:
    """Personen aus Namen und Gruppen, Kreis-Admin und Superadmin extra."""

    result: set[str] = set()
    for name in names:
        result |= GROUPS.get(name, {name})
    return frozenset(result)


GROUPS: dict[str, set[str]] = {
    # nach Rollenstufe (egal in welcher Organisation)
    "konten": set(ACCOUNTS),
    "ab_team": set(ACCOUNTS) - {"zuschauer"},
    "ab_admin": {"admin", "obm", "aadmin", "sg", "cadmin", "gadmin", "kreis", "super"},
    "server": {"kreis", "super"},
}
# nach Organisation
GROUPS |= {
    # irgendeine Rolle in OF B bzw. darüber
    "sieht_b": {"zuschauer", "team", "admin", "obm", "gteam", "gadmin", "kteam", "kreis", "super"},
    "bedient_c": {"cadmin", "gteam", "gadmin", "kteam", "kreis", "super"},
    "leitet_c": {"cadmin", "gadmin", "kreis", "super"},
    "bedient_b": {"team", "admin", "obm", "kteam", "kreis", "super"},
    "leitet_b": {"admin", "obm", "kreis", "super"},
    "bedient_a": {"ateam", "aadmin", "sg", "kteam", "kreis", "super"},
    "bedient_kreis": {"kteam", "kreis", "super"},
}
# Einsatz: führend OF B, beteiligt OF A
GROUPS |= {
    "einsatz_sehen": GROUPS["sieht_b"] | GROUPS["bedient_a"],
    "einsatz_bearbeiten": GROUPS["bedient_b"] | GROUPS["bedient_a"],
}


# ----------------------------------------------------------------------
# Ausgangszustand (einmal gebaut, je Prüfung kopiert)
# ----------------------------------------------------------------------


def _sources(ids: dict) -> list:
    return [
        source("a1", ids["a"]), source("a2", ids["a"]),
        source("b1", ids["b"]), source("b2", ids["b"]),
        source("c1", ids["c"]), source("frei", None),
    ]


def _auth(directory: Path) -> AuthService:
    return AuthService(
        str(directory / "users.yaml"),
        str(directory / "auth.secret"),
        database=Database(directory / "open-bos.db"),
    )


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("rechte")
    auth = _auth(directory)
    ids = build(auth)
    org = auth.ready()
    ids["c"] = org.create_organization(name="Ortsfeuerwehr C", kind="ortsfeuerwehr", parent_id=1)["id"]
    ids["leer"] = org.create_organization(name="Ortsfeuerwehr Leer", kind="ortsfeuerwehr", parent_id=ids["sg"])["id"]

    def account(name: str, role: str, organization: str) -> int:
        return auth.create_user(name, PASSWORD, role, organization_id=ids[organization])["user_id"]

    account("b-admin", "admin", "b")
    account("b-obm", "ortsbrandmeister", "b")
    account("a-team", "operator", "a")
    account("c-admin", "admin", "c")
    account("kreis-team", "operator", "root")
    for name, role in (("gemischt-team", "operator"), ("gemischt-admin", "admin")):
        org.set_membership(account(name, "viewer", "b"), ids["c"], role)
    ids["opfer"] = account("b-opfer", "viewer", "b")
    ids["doppelt"] = account("doppelt", "viewer", "b")
    org.set_membership(ids["doppelt"], ids["c"], "viewer")
    ids["chef"] = org.user_by_username("betreiber")["id"]
    ids["nachweis"] = org.add_qualification(ids["opfer"], kind="a1a3", actor="x")["id"]

    sources = {item.id: item for item in _sources(ids)}
    incidents = IncidentService(auth.org)
    team = auth.authenticate("b-team", PASSWORD)
    lead = auth.authenticate("b-admin", PASSWORD)

    def incident(**extra) -> int:
        number = incidents.create(
            team, lead_organization_id=ids["b"], alarm_at="2026-11-26T14:32", **extra
        )["id"]
        incidents.add_organization(team, number, ids["a"])
        return number

    ids["einsatz"] = incident()
    for source_id in ("a1", "b1"):
        incidents.add_source(lead if source_id == "b1" else auth.authenticate("kreis", PASSWORD),
                             ids["einsatz"], sources[source_id])
    incidents.add_participant(team, ids["einsatz"], role="fernpilot", name="Pilot")
    ids["person"] = incidents.participants(ids["einsatz"])[0]["id"]
    drawn = IncidentMap(incidents).add_item(
        team, ids["einsatz"], name="Q1",
        geometry={"type": "Polygon", "coordinates": [[[9.0, 53.0], [9.1, 53.0], [9.1, 53.1], [9.0, 53.0]]]},
    )
    ids["quadrant"] = drawn["id"]
    ids["zu"] = incident()
    incidents.set_status(lead, ids["zu"], "closed")

    checklists = ChecklistService(incidents)
    items = [{"text": "Akku"}]

    def checklist(**extra) -> dict:
        return checklists.create(team, title="Liste", items=items, **extra)

    for key, extra in (
        ("liste", {"organization_id": ids["b"]}),
        ("fertig", {"organization_id": ids["b"]}),
        ("einsatzliste", {"incident_id": ids["einsatz"]}),
    ):
        created = checklist(**extra)
        ids[key] = created["id"]
        ids[f"{key}_punkt"] = checklists.require(team, created["id"])["items"][0]["id"]
    checklists.set_status(team, ids["fertig"], "completed")
    kreis = auth.authenticate("kreis", PASSWORD)
    ids["vorlage_b"] = checklists.create_template(team, title="Wehr", items=items, organization_id=ids["b"])["id"]
    ids["vorlage_kreis"] = checklists.create_template(kreis, title="Kreis", items=items)["id"]
    store = DocumentStore(checklists, directory / "documents")
    for key, user, owner in (("dok_b", team, ids["b"]), ("dok_kreis", kreis, ids["root"])):
        ids[key] = store.upload(user, filename="a.pdf", data=b"%PDF-1.4 x", title=key, organization_id=owner)["id"]

    now = "2026-11-26T14:00:00+00:00"
    with org.db.engine.begin() as connection:
        for serial, owner in (("DA", ids["a"]), ("DB", ids["b"]), ("DB2", ids["b"]), ("DNEU", None)):
            connection.execute(insert(dji_devices).values(
                serial=serial, kind="aircraft", name=serial, organization_id=owner,
                blocked=False, first_seen=now, last_seen=now,
            ))
        connection.execute(
            update(dji_devices).where(dji_devices.c.serial == "DB2")
            .values(source_id="b2", gateway_serial="RCB00001")
        )
        connection.execute(insert(dji_devices).values(
            serial="RCB00001", kind="controller", name="RCB00001", organization_id=ids["b"],
            blocked=False, first_seen=now, last_seen=now,
        ))
        for serial in ("DA", "DB"):
            connection.execute(insert(incident_drones).values(
                incident_id=ids["einsatz"], serial=serial, name=serial, added_at=now,
            ))

    links = GuestLinkStore(directory / "guest_links.json")
    link, token = links.create(label="Gast", source_ids=["b1"], hours=24, created_by="b-team",
                               organization_id=ids["b"])
    ids["gastlink"] = link.id
    frei, _ = links.create(label="Frei", source_ids=["frei"], hours=24, created_by="kreis")
    ids["gastlink_frei"] = frei.id
    own, _ = links.create(label="Einsatz", source_ids=[], hours=24, created_by="b-team",
                          organization_id=ids["b"], incident_id=ids["einsatz"])
    ids["einsatzlink"] = own.id

    org.db.engine.dispose()
    (directory / "ids.json").write_text(json.dumps({**ids, "token": token}))
    return directory


# ----------------------------------------------------------------------
# Welt: frische Kopie samt ersetzter Hardware-Dienste
# ----------------------------------------------------------------------


def _fake_hardware(monkeypatch, directory: Path) -> None:
    """Alles, was Video, Dateien oder das Netz anfasst."""

    from open_bos_stream.api import config as config_api
    from open_bos_stream.api import dji as dji_api
    from open_bos_stream.api import incidents as incidents_api
    from open_bos_stream.core import container

    files = [
        f"{kind}_{source_id}_20260101_120000.{ending}"
        for kind, ending in (("recording", "mp4"), ("snapshot", "jpg"))
        for source_id in ("a1", "b1", "frei")
    ]
    media = directory / "media.bin"
    media.write_bytes(b"x")
    for library, prefix in ((container.recording_library, "recording"), (container.snapshot_library, "snapshot")):
        own = [{"name": name} for name in files if name.startswith(prefix)]
        monkeypatch.setattr(library, "list", lambda own=own: list(own))
        monkeypatch.setattr(library, "get_file", lambda name: media)
        monkeypatch.setattr(library, "delete", lambda name: True)
        monkeypatch.setattr(library, "set_protected", lambda name, value: True)
    monkeypatch.setattr(container.media_library, "list", lambda: [{"name": name} for name in files])
    monkeypatch.setattr(container.playback_cache, "prepare", lambda file: media)
    monkeypatch.setattr(container.playback_cache, "remove", lambda file: None)
    monkeypatch.setattr(container.recording_service, "start", lambda **kwargs: None)
    monkeypatch.setattr(container.recording_service, "stop", lambda **kwargs: None)
    monkeypatch.setattr(container.recording_service, "statuses", lambda: [])
    monkeypatch.setattr(container.snapshot_service, "create", lambda source_id: Path(f"snapshot_{source_id}_20260101_120000.jpg"))
    monkeypatch.setattr(container.dashboard_service, "status", lambda: {
        "sources": [{"id": item.id} for item in container.config.sources],
        "recordings": [], "stream_outputs": [], "server_load": None,
    })
    monkeypatch.setattr(container.dashboard_service, "probe_source", lambda source_id: {})
    for name in ("acquire", "status"):
        monkeypatch.setattr(container.fullscreen_relay_manager, name, lambda *args: {})
    monkeypatch.setattr(container.fullscreen_relay_manager, "release", lambda *args: None)
    monkeypatch.setattr(container.push_service, "enqueue", lambda notice: True)
    monkeypatch.setattr(incidents_api, "capture_weather", lambda *args, **kwargs: True)
    monkeypatch.setattr(IncidentViews, "media",
                        lambda self, incident: [{"name": files[3], "type": "snapshot"}])
    monkeypatch.setattr(container.dji, "load_config", lambda: SimpleNamespace(
        licensed=True, app_id="1", app_key="k", license="l", platform_name="p",
        workspace=lambda: "w", public_address=lambda host: host,
        pilot_username="u", pilot_password="p",
        device_accounts=True, public_host="video.example.test",
    ))
    # Fernsteuerung: Drohnen senden, Befehle werden nur gezählt.
    monkeypatch.setattr(dji_api.accounts, "create", lambda serial: "neues-passwort")
    monkeypatch.setattr(dji_api.accounts, "remove", lambda serial: None)
    monkeypatch.setattr(DroneService, "_state", lambda self, serial, now: {"online": True})
    monkeypatch.setattr(LiveControl, "video_id", lambda self, aircraft: "kamera")
    monkeypatch.setattr(LiveControl, "lenses", lambda self, aircraft: ["wide", "zoom"])

    async def applied(candidate):
        config_api.applied_candidate = candidate
        return {"success": True, "message": ""}

    monkeypatch.setattr(config_api, "applied_candidate", None, raising=False)
    monkeypatch.setattr(config_api, "apply_config", applied)


@pytest.fixture
def world(template: Path, tmp_path: Path, monkeypatch):
    from open_bos_stream.core import container

    ids = json.loads((template / "ids.json").read_text())
    real = container.auth_service
    result = SimpleNamespace(ids=ids, auth=None, published=[])
    monkeypatch.setattr(container.dji, "broker", SimpleNamespace(
        connected=True, publish=lambda topic, payload: result.published.append(topic) or True,
    ))
    counter = iter(range(100_000))

    # Die Router lesen das Protokoll aus dem Container (api/deps.py).
    monkeypatch.setattr(container, "server_event_log", ServerEventLog(None))
    sources = _sources(ids)
    monkeypatch.setattr(container.config, "sources", sources)
    monkeypatch.setattr(container.config_loader, "load",
                        lambda: container.config.model_copy(deep=True, update={"sources": _sources(ids)}))
    _fake_hardware(monkeypatch, tmp_path)
    monkeypatch.setattr(container.account_mail_service, "send_link", lambda *args: None)

    def update_source(source_id, changed) -> None:
        result.published.append(f"Empfang {source_id}")
        kept = [item for item in container.config.sources if item.id != source_id]
        container.config.sources = kept + ([changed] if changed else [])

    monkeypatch.setattr(container.dji, "config_apply", SimpleNamespace(update_source=update_source))

    def reset() -> None:
        result.published.clear()
        container.config.sources = _sources(ids)
        directory = tmp_path / str(next(counter))
        shutil.copytree(template, directory)
        auth = _auth(directory)
        auth.ready()
        bind_auth(monkeypatch, auth)
        monkeypatch.setattr(real, "_revoked_cache", None, raising=False)
        links = GuestLinkStore(directory / "guest_links.json")
        monkeypatch.setattr(real, "guest_links", links)
        monkeypatch.setattr(container, "guest_link_store", links)
        monkeypatch.setattr(container, "guest_link_store", links)
        monkeypatch.setattr(container, "documents_directory", directory / "documents")
        result.auth = real

    def client(persona: str) -> TestClient:
        browser = TestClient(app)
        if persona == "gast":
            link = real.guest_links.active_link(ids["gastlink"])
            browser.cookies.set(real.COOKIE_NAME, real.create_guest_token(link))
        elif persona != "anonym":
            account = real.authenticate(ACCOUNTS[persona], PASSWORD)
            browser.cookies.set(real.COOKIE_NAME, real.create_token(account))
        return browser

    result.reset = reset
    result.client = client
    reset()
    return result


# ----------------------------------------------------------------------
# Teil 1: Mindestrolle je Route
# ----------------------------------------------------------------------

GATE_LEVELS = {
    "public": frozenset(PERSONAS),
    "guest": who("gast", "konten"),
    "viewer": who("konten"),
    "operator": who("ab_team"),
    "admin": who("ab_admin"),
    "server": who("server"),
    "super": who("super"),
}

GATES = {
    "public": """
        GET /auth/status; POST /auth/login; POST /auth/logout; POST /auth/setup
        GET /passwort; POST /auth/password/forgot; POST /auth/password/check
        POST /auth/password/set
        GET /dji; GET /g/{token}; GET /login; GET /sw.js; GET /display/stream
        POST /internal/mediamtx/auth
        GET /map/api/v1/workspaces/{workspace_id}/element-groups
        POST /map/api/v1/workspaces/{workspace_id}/element-groups/{group_id}/elements
        PUT /map/api/v1/workspaces/{workspace_id}/elements/{element_id}
        DELETE /map/api/v1/workspaces/{workspace_id}/elements/{element_id}
        GET /manage/api/v1/workspaces/{workspace_id}/devices/topologies
    """,
    "guest": """
        GET /auth/media-access; GET /auth/media-token
        DELETE /auth/simulation
        POST /dashboard/sources/{source_id}/fullscreen
        GET /dashboard/sources/{source_id}/fullscreen/{lease_id}
        DELETE /dashboard/sources/{source_id}/fullscreen/{lease_id}
        GET /guest; GET /guest/status; GET /guest/incident-map; GET /guest/incident-positions
        GET /guest/incident-coverage
        GET /api/map/aerial/status; GET /api/map/aerial/tiles/{z}/{x}/{y}.webp
        GET /api/map/basemap/fonts/{fontstack}/{glyph_range}.pbf
        GET /api/map/basemap/sprites/{filename}; GET /api/map/basemap/style/{variant}.json
        GET /api/map/basemap/tiles/{z}/{x}/{y}.pbf; GET /api/map/basemaps; GET /api/map/config
        GET /api/map/dipul/info; GET /api/map/dipul/layers
        GET /api/map/dipul/tiles/{group}/{z}/{x}/{y}.png
        GET /api/map/glyphs/{fontstack}/{glyph_range}.pbf; GET /api/map/layers
        GET /api/map/layers/{name}; GET /api/map/maps; GET /api/map/style; GET /api/map/styles
        GET /api/map/{name}/config; GET /api/map/{name}/tiles/{z}/{x}/{y}
        GET /api/weather; GET /api/weather/radar; GET /api/weather/radar/frames
        GET /api/weather/radar/tiles/{offset}/{z}/{x}/{y}.png
        GET /api/weather/radar/time/{stamp}/{z}/{x}/{y}.png
    """,
    "viewer": """
        GET /; GET /dashboard/status; GET /stream/status
        GET /api/org/me; PATCH /api/org/me; GET /api/org/meta; GET /api/org/organizations
        POST /api/org/users/{user_id}/qualifications
        DELETE /api/org/qualifications/{qualification_id}
        GET /api/push; POST /api/push/test; POST /api/push/subscriptions
        PUT /api/push/subscriptions/{subscription_id}
        DELETE /api/push/subscriptions/{subscription_id}
        GET /api/checklists; POST /api/checklists
        GET /api/checklists/templates/{template_id}; POST /api/checklists/templates
        PUT /api/checklists/templates/{template_id}
        DELETE /api/checklists/templates/{template_id}
        GET /api/checklists/{checklist_id}; PATCH /api/checklists/{checklist_id}
        DELETE /api/checklists/{checklist_id}; POST /api/checklists/{checklist_id}/status
        POST /api/checklists/{checklist_id}/items
        PUT /api/checklists/{checklist_id}/items/{item_id}
        DELETE /api/checklists/{checklist_id}/items/{item_id}
        GET /api/documents; POST /api/documents; GET /api/documents/{document_id}/file
        DELETE /api/documents/{document_id}
        GET /api/dji/devices; GET /api/dji/live; GET /api/drones/history; GET /api/drones/sources
        GET /api/pilot-elements
        GET /api/flights; GET /api/flights.csv; GET /api/flights/mine
        PATCH /api/flights/{flight_id}; GET /api/flights/{flight_id}/pilots
        GET /api/drones/batteries
        PUT /api/dji/devices/{serial}/live
        POST /api/dji/devices/{serial}/live/start; POST /api/dji/devices/{serial}/live/stop
        GET /api/incidents; POST /api/incidents; GET /api/incidents/{incident_id}
        PATCH /api/incidents/{incident_id}; DELETE /api/incidents/{incident_id}
        POST /api/incidents/{incident_id}/status
        POST /api/incidents/{incident_id}/organizations
        DELETE /api/incidents/{incident_id}/organizations/{organization_id}
        POST /api/incidents/{incident_id}/participants
        PATCH /api/incidents/{incident_id}/participants/{participant_id}
        DELETE /api/incidents/{incident_id}/participants/{participant_id}
        POST /api/incidents/{incident_id}/sources
        DELETE /api/incidents/{incident_id}/sources/{source_id}
        POST /api/incidents/{incident_id}/notes; POST /api/incidents/{incident_id}/weather
        GET /api/incidents/{incident_id}/media/{name}; GET /api/incidents/{incident_id}/report
        GET /api/incidents/{incident_id}/export; GET /api/incidents/{incident_id}/export.zip
        GET /api/incidents/{incident_id}/map; POST /api/incidents/{incident_id}/map/items
        POST /api/incidents/{incident_id}/map/grid
        POST /api/incidents/{incident_id}/map/items/from-pilot/{element_id}
        PATCH /api/incidents/{incident_id}/map/items/{item_id}
        DELETE /api/incidents/{incident_id}/map/items/{item_id}
        PUT /api/incidents/{incident_id}/map/position
        POST /api/incidents/{incident_id}/map/marks
        PATCH /api/incidents/{incident_id}/map/marks/{mark_id}
        DELETE /api/incidents/{incident_id}/map/marks/{mark_id}
        POST /api/incidents/{incident_id}/map/marks/from-pilot/{element_id}
        GET /api/incidents/{incident_id}/map/coverage
        POST /api/incidents/{incident_id}/guest-links
        DELETE /api/incidents/{incident_id}/guest-links/{link_id}
        GET /api/incidents/{incident_id}/drones
        POST /api/incidents/{incident_id}/drones/{serial}
        DELETE /api/incidents/{incident_id}/drones/{serial}
        GET /api/incidents/{incident_id}/positions
        PUT /api/incidents/{incident_id}/location; DELETE /api/incidents/{incident_id}/location
        GET /api/incidents/{incident_id}/telemetry.csv
        GET /api/incidents/{incident_id}/telemetry.jsonl
    """,
    "operator": """
        GET /api/dji/pilot-config; POST /api/dji/pilot-account; POST /api/dji/pilot-token
        POST /api/dji/pilot-live
        GET /guest-links; POST /guest-links
        DELETE /guest-links/{link_id}; GET /media/files
        GET /recording/files; GET /recording/download/{filename}; GET /recording/play/{filename}
        GET /recording/play-compatible/{filename}; DELETE /recording/{filename}
        PUT /recording/{filename}/protected
        POST /recording/sources/{source_id}/start; POST /recording/sources/{source_id}/stop
        GET /snapshot/files; GET /snapshot/download/{filename}; GET /snapshot/view/{filename}
        DELETE /snapshot/{filename}; PUT /snapshot/{filename}/protected
        POST /snapshot/sources/{source_id}
    """,
    "admin": """
        GET /config/; PUT /config/sources; POST /dashboard/sources/{source_id}/probe
        POST /encoder/; GET /stream/inputs; GET /system/video-devices
        PATCH /api/dji/devices/{serial}; DELETE /api/dji/devices/{serial}
        PATCH /api/drones/batteries/{serial}
        GET /api/org/audit; POST /api/org/organizations
        PATCH /api/org/organizations/{organization_id}
        DELETE /api/org/organizations/{organization_id}
        GET /api/org/users; POST /api/org/users; PATCH /api/org/users/{user_id}
        POST /api/org/users/{user_id}/password-link
        DELETE /api/org/users/{user_id}
        PUT /api/org/users/{user_id}/memberships/{organization_id}
        DELETE /api/org/users/{user_id}/memberships/{organization_id}
    """,
    "server": """
        GET /dashboard/diagnostics; POST /config/test; GET /system/health; GET /system/info
        GET /system/backup; GET /system/load-history
        GET /system/stream-log; POST /stream/start; POST /stream/stop
        GET /api/weather/settings; PUT /api/weather/settings
    """,
    "super": """
        GET /auth/simulation; POST /auth/simulation
        GET /api/org/roles; POST /api/org/roles
        PATCH /api/org/roles/{role_key}; DELETE /api/org/roles/{role_key}
        PUT /config/; PUT /config/media-capture; PUT /config/source-profiles
        PUT /config/storage; POST /config/restore; POST /system/reboot
        GET /config/notifications; PUT /config/notifications; POST /config/notifications/test
        GET /display/config; PUT /display/config; GET /display/status
        GET /stream-output/status; POST /stream-output/stop-all
        POST /stream-output/{name}/start; POST /stream-output/{name}/stop
        GET /web-access/config; PUT /web-access/config; GET /web-access/status
    """,
}


def _gate_routes() -> dict[str, str]:
    result = {}
    for level, block in GATES.items():
        for entry in block.replace("\n", ";").split(";"):
            if entry.strip():
                route = entry.strip()
                assert route not in result, f"doppelt: {route}"
                result[route] = level
    return result


def _app_routes() -> set[str]:
    def walk(routes):
        for route in routes:
            # WebSockets haben keine Methoden; sie prüfen ihren Token selbst.
            if hasattr(route, "dependant") and hasattr(route, "methods"):
                for method in route.methods:
                    yield f"{method} {route.path}"
            else:
                nested = getattr(route, "original_router", None) or route
                yield from walk(getattr(nested, "routes", []))

    return set(walk(app.routes))


def test_every_route_has_a_listed_permission() -> None:
    """Neue Routen brauchen hier eine ausdrückliche Einordnung."""

    assert _app_routes() == set(_gate_routes())
    unknown = {rule[0] for rule in RULES} - set(_gate_routes())
    assert not unknown


@pytest.mark.parametrize("level", list(GATES))
def test_minimum_role_per_route(world, monkeypatch, level: str) -> None:
    async def reached(**kwargs):
        # Die Rollenprüfung ist durch; die Aktion selbst läuft nicht.
        return Response(status_code=299)

    monkeypatch.setattr(fastapi.routing, "run_endpoint_function", reached)
    wrong = []
    clients = {persona: world.client(persona) for persona in PERSONAS}
    for route, route_level in _gate_routes().items():
        if route_level != level:
            continue
        method, path = route.split(" ", 1)
        url = path.replace("{", "").replace("}", "")
        allowed = set()
        for persona, browser in clients.items():
            response = browser.request(method, url, follow_redirects=False)
            # 422: Rolle genügt, nur die (leere) Anfrage passt nicht.
            if response.status_code in (299, 422):
                allowed.add(persona)
            else:
                assert response.status_code in (303, 401, 403), (route, persona, response.status_code)
        if allowed != set(GATE_LEVELS[level]):
            wrong.append((route, sorted(allowed ^ GATE_LEVELS[level])))
    assert not wrong


# ----------------------------------------------------------------------
# Teil 2: Es zählt auch die Organisation
# ----------------------------------------------------------------------

E = "/api/incidents/{einsatz}"
Z = "/api/incidents/{zu}"
B1 = "recording_b1_20260101_120000.mp4"
FREI = "recording_frei_20260101_120000.mp4"
SNAP = "snapshot_b1_20260101_120000.jpg"
USERS = "/api/org/users"
ORGS = "/api/org/organizations"
NEW_USER = {"username": "neu-konto", "password": PASSWORD, "first_name": "N", "last_name": "N", "role": "viewer"}
POLYGON = {"type": "Polygon", "coordinates": [[[9.0, 53.0], [9.1, 53.0], [9.1, 53.1], [9.0, 53.0]]]}
LINK = {"label": "x", "hours": 1}


def rule(route: str, url: str, allowed, body=None, case: str = ""):
    """route wie in GATES; {…} in url und body wird aus der Welt ersetzt."""

    return (route, url, frozenset(allowed), body, case)


def _incident_rules() -> list:
    view, edit = who("einsatz_sehen"), who("einsatz_bearbeiten")
    lead_team, lead_admin = who("bedient_b"), who("leitet_b")
    base = "/api/incidents/{incident_id}"
    rules = [
        rule("POST /api/incidents", "/api/incidents", lead_team, {"lead_organization_id": "{b}"}),
        rule(f"GET {base}", E, view),
        rule(f"GET {base}/report", E + "/report", view),
        rule(f"GET {base}/export", Z + "/export", who("leitet_b")),
        rule(f"GET {base}/export.zip", Z + "/export.zip", who("leitet_b")),
        rule(f"GET {base}/map", E + "/map", view),
        rule(f"GET {base}/drones", E + "/drones", view),
        rule(f"GET {base}/positions", E + "/positions", view),
        rule(f"GET {base}/telemetry.csv", E + "/telemetry.csv", view),
        rule(f"GET {base}/telemetry.jsonl", E + "/telemetry.jsonl", view),
        rule(f"GET {base}/media/{{name}}", E + "/media/snapshot_a1_20260101_120000.jpg", view),
        rule(f"PUT {base}/location", E + "/location", view, {"latitude": 53.0, "longitude": 9.0}),
        rule(f"PATCH {base}", E, edit, {"keyword": "neu"}),
        rule(f"PATCH {base}", E, lead_admin, {"lead_organization_id": "{a}"}, "Führung abgeben"),
        rule(f"PATCH {base}", Z, lead_admin, {"keyword": "neu"}, "abgeschlossen"),
        rule(f"POST {base}/status", E + "/status", edit, {"status": "ended"}, "beenden"),
        rule(f"POST {base}/status", E + "/status", lead_admin, {"status": "closed"}, "abschließen"),
        rule(f"POST {base}/status", Z + "/status", lead_admin, {"status": "running"}, "wieder öffnen"),
        rule(f"DELETE {base}", E, lead_admin),
        rule(f"POST {base}/organizations", E + "/organizations", edit, {"organization_id": "{c}"}),
        rule(f"DELETE {base}/organizations/{{organization_id}}", E + "/organizations/{a}", lead_team),
        rule(f"POST {base}/participants", E + "/participants", edit, {"role": "fernpilot", "name": "x"}),
        rule(f"PATCH {base}/participants/{{participant_id}}", E + "/participants/{person}", edit, {"note": "x"}),
        rule(f"DELETE {base}/participants/{{participant_id}}", E + "/participants/{person}", edit),
        rule(f"POST {base}/sources", E + "/sources", lead_team, {"source_id": "b2"}, "Drohne B"),
        rule(f"POST {base}/sources", E + "/sources", who("bedient_a"), {"source_id": "a2"}, "Drohne A"),
        rule(f"DELETE {base}/sources/{{source_id}}", E + "/sources/b1", lead_team, case="Drohne B"),
        rule(f"DELETE {base}/sources/{{source_id}}", E + "/sources/a1", edit, case="Drohne A"),
        rule(f"POST {base}/drones/{{serial}}", E + "/drones/DB2", lead_team),
        rule(f"DELETE {base}/drones/{{serial}}", E + "/drones/DB", lead_team, case="Drohne B"),
        rule(f"DELETE {base}/drones/{{serial}}", E + "/drones/DA", edit, case="Drohne A"),
        rule(f"POST {base}/notes", E + "/notes", edit, {"text": "x"}),
        rule(f"POST {base}/weather", E + "/weather", edit),
        rule(f"POST {base}/map/items", E + "/map/items", edit, {"name": "Q2", "geometry": POLYGON}),
        rule(f"POST {base}/map/grid", E + "/map/grid", edit,
             {"west": 9.0, "south": 53.0, "east": 9.1, "north": 53.1, "rows": 2, "columns": 2, "prefix": "R"}),
        rule(f"PATCH {base}/map/items/{{item_id}}", E + "/map/items/{quadrant}", edit, {"note": "x"}),
        rule(f"DELETE {base}/map/items/{{item_id}}", E + "/map/items/{quadrant}", edit),
        rule(f"PUT {base}/map/position", E + "/map/position", edit, {"latitude": 53.0, "longitude": 9.0}),
        rule(f"POST {base}/map/marks", E + "/map/marks", edit,
             {"kind": "finding", "latitude": 53.0, "longitude": 9.0, "label": "Jacke"}),
        rule(f"GET {base}/map/coverage", E + "/map/coverage", view),
        rule(f"POST {base}/guest-links", E + "/guest-links", edit, LINK),
        rule(f"DELETE {base}/guest-links/{{link_id}}", E + "/guest-links/{einsatzlink}", edit),
    ]
    return rules


def _checklist_rules() -> list:
    base = "/api/checklists"
    one = f"{base}/{{checklist_id}}"
    template = f"{base}/templates/{{template_id}}"
    view_b, team_b, admin_b = who("sieht_b"), who("bedient_b"), who("leitet_b")
    rules = [
        rule(f"POST {base}", base, team_b, {"title": "x", "organization_id": "{b}"}, "eigene Liste"),
        rule(f"POST {base}", base, who("einsatz_bearbeiten"), {"title": "x", "incident_id": "{einsatz}"}, "im Einsatz"),
        rule(f"GET {one}", base + "/{liste}", view_b, case="eigene Liste"),
        rule(f"GET {one}", base + "/{einsatzliste}", who("einsatz_sehen"), case="im Einsatz"),
        rule(f"POST {one}/status", base + "/{liste}/status", team_b, {"status": "completed"}, "abschließen"),
        rule(f"POST {one}/status", base + "/{fertig}/status", admin_b, {"status": "open"}, "wieder öffnen"),
    ]
    for key, allowed, case in (
        ("liste", team_b, "offen"),
        ("fertig", admin_b, "abgeschlossen"),
        ("einsatzliste", who("einsatz_bearbeiten"), "im Einsatz"),
    ):
        url = f"{base}/{{{key}}}"
        item = f"{url}/items/{{{key}_punkt}}"
        rules += [
            rule(f"PATCH {one}", url, allowed, {"title": "neu"}, case),
            rule(f"DELETE {one}", url, allowed, case=case),
            rule(f"POST {one}/items", url + "/items", allowed, {"text": "x"}, case),
            rule(f"PUT {one}/items/{{item_id}}", item, allowed, {"checked": True}, case),
            rule(f"DELETE {one}/items/{{item_id}}", item, allowed, case=case),
        ]
    for key, view, manage, owner, case in (
        ("b", view_b, team_b, "{b}", "Wehr"),
        ("kreis", who("konten"), who("bedient_kreis"), "{root}", "Landkreis"),
    ):
        url = f"{base}/templates/{{vorlage_{key}}}"
        upload = f"/api/documents?filename=a.pdf&title=x&organization_id={owner}"
        rules += [
            rule(f"POST {base}/templates", base + "/templates", manage, {"title": "x", "organization_id": owner}, case),
            rule(f"GET {template}", url, view, case=case),
            rule(f"PUT {template}", url, manage, {"title": "neu"}, case),
            rule(f"DELETE {template}", url, manage, case=case),
            rule("POST /api/documents", upload, manage, b"%PDF-1.4 x", case),
            rule("GET /api/documents/{document_id}/file", f"/api/documents/{{dok_{key}}}/file", view, case=case),
            rule("DELETE /api/documents/{document_id}", f"/api/documents/{{dok_{key}}}", manage, case=case),
        ]
    return rules


def _media_rules() -> list:
    team_b, admin_b, server = who("bedient_b"), who("leitet_b"), who("server")
    # Wer die Drohne b1 sehen darf: auch Beteiligte des laufenden Einsatzes.
    see_b1 = who("einsatz_sehen")
    full = "/dashboard/sources/{source_id}/fullscreen"
    rules = [
        rule("POST /recording/sources/{source_id}/start", "/recording/sources/b1/start", team_b),
        rule("POST /recording/sources/{source_id}/stop", "/recording/sources/b1/stop", team_b),
        rule("POST /snapshot/sources/{source_id}", "/snapshot/sources/b1", team_b),
        rule("POST /recording/sources/{source_id}/start", "/recording/sources/frei/start", server, case="ohne Wehr"),
        rule("POST /snapshot/sources/{source_id}", "/snapshot/sources/frei", server, case="ohne Wehr"),
        rule("GET /recording/download/{filename}", f"/recording/download/{B1}", team_b),
        rule("GET /recording/play/{filename}", f"/recording/play/{B1}", team_b),
        rule("GET /recording/play-compatible/{filename}", f"/recording/play-compatible/{B1}", team_b),
        rule("PUT /recording/{filename}/protected", f"/recording/{B1}/protected", team_b, {"protected": True}),
        rule("DELETE /recording/{filename}", f"/recording/{B1}", admin_b),
        rule("GET /recording/download/{filename}", f"/recording/download/{FREI}", server, case="ohne Wehr"),
        rule("GET /snapshot/download/{filename}", f"/snapshot/download/{SNAP}", team_b),
        rule("GET /snapshot/view/{filename}", f"/snapshot/view/{SNAP}", team_b),
        rule("PUT /snapshot/{filename}/protected", f"/snapshot/{SNAP}/protected", team_b, {"protected": True}),
        rule("DELETE /snapshot/{filename}", f"/snapshot/{SNAP}", admin_b),
        rule("POST /guest-links", "/guest-links", team_b, {**LINK, "source_ids": ["b1"]}),
        rule("POST /guest-links", "/guest-links", server, {**LINK, "source_ids": ["frei"]}, "ohne Wehr"),
        rule("DELETE /guest-links/{link_id}", "/guest-links/{gastlink}", team_b),
        rule("DELETE /guest-links/{link_id}", "/guest-links/{gastlink_frei}", server, case="ohne Wehr"),
        rule(f"POST {full}", "/dashboard/sources/b1/fullscreen", see_b1 | {"gast"}),
        rule(f"GET {full}/{{lease_id}}", "/dashboard/sources/b1/fullscreen/x", see_b1 | {"gast"}),
        rule(f"DELETE {full}/{{lease_id}}", "/dashboard/sources/b1/fullscreen/x", see_b1 | {"gast"}),
        rule(f"POST {full}", "/dashboard/sources/c1/fullscreen", who("bedient_c"), case="Drohne C"),
        rule("POST /recording/sources/{source_id}/start", "/recording/sources/c1/start", who("bedient_c"), case="Drohne C"),
        # Admin der Wehr, der die Drohne gehört; Sehen allein genügt nicht.
        rule("POST /dashboard/sources/{source_id}/probe", "/dashboard/sources/b1/probe", admin_b),
        rule("POST /dashboard/sources/{source_id}/probe", "/dashboard/sources/frei/probe", server, case="ohne Wehr"),
    ]
    return rules


def _organisation_rules() -> list:
    admin_b, server, above_a = who("leitet_b"), who("server"), who("sg", "server")
    org = f"{ORGS}/{{organization_id}}"
    user = f"{USERS}/{{user_id}}"
    membership = f"{user}/memberships/{{organization_id}}"
    return [
        rule(f"PATCH {org}", ORGS + "/{b}", admin_b, {"short_name": "neu"}, "Name"),
        rule(f"PATCH {org}", ORGS + "/{sg}", above_a, {"short_name": "neu"}, "Name Samtgemeinde"),
        rule(f"PATCH {org}", ORGS + "/{b}", server, {"archived": True}, "archivieren"),
        rule(f"POST {ORGS}", ORGS, above_a, {"name": "Neu", "kind": "ortsfeuerwehr", "parent_id": "{sg}"}, "darunter"),
        rule(f"POST {ORGS}", ORGS, who("super"), {"name": "Neu", "kind": "landkreis"}, "oberste"),
        rule(f"DELETE {org}", ORGS + "/{leer}", above_a),
        rule(f"POST {USERS}", USERS, admin_b, {**NEW_USER, "organization_id": "{b}"}),
        rule(f"PATCH {user}", USERS + "/{opfer}", admin_b, {"password": "ganz-neues-passwort"}, "Passwort"),
        rule(f"PATCH {user}", USERS + "/{doppelt}", server, {"nickname": "x"}, "auch in OF C"),
        rule(f"PATCH {user}", USERS + "/{chef}", who("super"), {"nickname": "x"}, "Superadmin-Konto"),
        rule(f"PATCH {user}", USERS + "/{opfer}", who("super"), {"platform_admin": True}, "zum Superadmin"),
        rule(f"DELETE {user}", USERS + "/{opfer}", admin_b),
        rule(f"POST {user}/password-link", USERS + "/{opfer}/password-link", admin_b),
        rule(f"POST {user}/password-link", USERS + "/{doppelt}/password-link", server, case="auch in OF C"),
        rule(f"POST {user}/password-link", USERS + "/{chef}/password-link", who("super"), case="Superadmin-Konto"),
        rule(f"PUT {membership}", USERS + "/{opfer}/memberships/{b}", admin_b, {"roles": ["admin"]}),
        rule(f"PUT {membership}", USERS + "/{chef}/memberships/{b}", who("super"), {"roles": ["viewer"]}, "Superadmin-Konto"),
        rule(f"DELETE {membership}", USERS + "/{opfer}/memberships/{b}", admin_b),
        rule(f"POST {user}/qualifications", USERS + "/{opfer}/qualifications", admin_b, {"kind": "a2"}),
        rule("DELETE /api/org/qualifications/{qualification_id}", "/api/org/qualifications/{nachweis}", admin_b),
    ]


def _device_rules() -> list:
    device = "/api/dji/devices/{serial}"
    any_admin = who("ab_admin")
    return [
        rule(f"PATCH {device}", "/api/dji/devices/DB", who("leitet_b"), {"name": "neu"}),
        rule(f"DELETE {device}", "/api/dji/devices/DB2", who("leitet_b")),
        rule(f"PATCH {device}", "/api/dji/devices/DNEU", any_admin, {"name": "neu"}, "nicht zugeordnet"),
        rule(f"PATCH {device}", "/api/dji/devices/DNEU", who("leitet_b"), {"organization_id": "{b}"}, "übernehmen"),
        rule("GET /api/dji/pilot-config", "/api/dji/pilot-config", who("ab_team")),
        # Livebild: richten Admins ein, bedient das Drohnenteam der Wehr.
        rule(f"PUT {device}/live", "/api/dji/devices/DB/live", who("leitet_b"), {"enabled": True}, "einschalten"),
        rule(f"PUT {device}/live", "/api/dji/devices/DB2/live", who("leitet_b"), {"record": False}, "ändern"),
        rule(f"PUT {device}/live", "/api/dji/devices/DB2/live", who("bedient_b"), {"autostart": True}, "Autostart"),
        rule(f"PUT {device}/live", "/api/dji/devices/DB2/live", who("bedient_b"), {"quality": 2}, "Qualität"),
        rule(f"POST {device}/live/start", "/api/dji/devices/DB2/live/start", who("bedient_b")),
        rule(f"POST {device}/live/stop", "/api/dji/devices/DB2/live/stop", who("bedient_b")),
        rule("POST /api/dji/pilot-account", "/api/dji/pilot-account", who("bedient_b"),
             {"serial": "RCB00001"}, "Fernsteuerung der Wehr"),
        rule("POST /api/dji/pilot-account", "/api/dji/pilot-account", who("ab_team"),
             {"serial": "RCNEU0001"}, "unbekannte Fernsteuerung"),
        rule("POST /api/dji/pilot-live", "/api/dji/pilot-live", who("bedient_b"),
             {"serial": "RCB00001"}, "Fernsteuerung der Wehr"),
    ]


RULES = (
    _incident_rules() + _checklist_rules() + _media_rules()
    + _organisation_rules() + _device_rules()
)


def _stored(world) -> tuple:
    """Alles Gespeicherte, um unbemerkte Änderungen zu erkennen."""

    auth = world.auth
    connection = auth.org.db.engine.raw_connection()
    try:
        tables = tuple(connection.driver_connection.iterdump())
    finally:
        connection.close()
    links = tuple((link.id, link.revoked_at) for link in auth.guest_links.list())
    return tables, links, tuple(world.published)


def _fill(value, ids: dict):
    if isinstance(value, dict):
        return {key: _fill(item, ids) for key, item in value.items()}
    if isinstance(value, list):
        return [_fill(item, ids) for item in value]
    if isinstance(value, str) and value.startswith("{") and value.endswith("}") and value[1:-1] in ids:
        return ids[value[1:-1]]
    if isinstance(value, str):
        return value.format_map(ids)
    return value


@pytest.mark.parametrize(
    "entry", RULES, ids=[f"{item[0]} [{item[4]}]" if item[4] else item[0] for item in RULES]
)
def test_permission_depends_on_organisation(world, entry) -> None:
    route, url, expected, body, _case = entry
    method = route.split(" ", 1)[0]
    target = _fill(url, world.ids)
    options = {}
    if isinstance(body, bytes):
        options["content"] = body
    elif body is not None:
        options["json"] = _fill(body, world.ids)

    allowed, odd = set(), {}
    for persona in PERSONAS:
        browser = world.client(persona)
        before = None if method == "GET" else _stored(world)
        response = browser.request(method, target, **options)
        status = response.status_code
        if before is not None and status >= 400:
            # Eine Ablehnung nach getaner Arbeit wäre keine.
            assert _stored(world) == before, (persona, status)
        if status < 400:
            allowed.add(persona)
            if method != "GET":
                world.reset()
        # 404: Fremdes verhält sich wie nicht vorhanden. 409/422 bei
        # Konten: Der Dienst lehnt ab, bevor etwas geschieht.
        elif status not in (401, 403, 404):
            odd[persona] = (status, response.text[:160])
    assert not odd
    assert allowed == set(expected), {
        "zu viel": sorted(allowed - expected), "zu wenig": sorted(expected - allowed),
    }


# ----------------------------------------------------------------------
# Teil 3: Was Listen zeigen
# ----------------------------------------------------------------------


def _listed(world, url: str, pick) -> dict[str, set]:
    result = {}
    for persona in ACCOUNTS:
        response = world.client(persona).get(url)
        result[persona] = set(pick(response.json())) if response.status_code == 200 else set()
    return result


def _expect(world, url: str, pick, visible: dict) -> None:
    """visible: Eintrag → Personen, die ihn sehen."""

    actual = _listed(world, url, pick)
    for item, expected in visible.items():
        seen = {persona for persona, items in actual.items() if item in items}
        assert seen == set(expected) - {"anonym", "gast"}, (url, item, sorted(seen ^ set(expected)))


def test_incident_and_checklist_lists(world) -> None:
    ids = world.ids
    _expect(world, "/api/incidents", lambda data: [item["id"] for item in data["incidents"]],
            {ids["einsatz"]: who("einsatz_sehen")})
    _expect(world, "/api/checklists", lambda data: [item["id"] for item in data["checklists"]],
            {ids["liste"]: who("sieht_b"), ids["einsatzliste"]: who("einsatz_sehen")})
    _expect(world, "/api/checklists", lambda data: [item["id"] for item in data["templates"]],
            {ids["vorlage_b"]: who("sieht_b"), ids["vorlage_kreis"]: who("konten")})
    _expect(world, "/api/checklists",
            lambda data: [item["id"] for item in data["templates"] if item["can_manage"]],
            {ids["vorlage_b"]: who("bedient_b"), ids["vorlage_kreis"]: who("bedient_kreis")})
    _expect(world, "/api/documents", lambda data: [item["id"] for item in data["documents"]],
            {ids["dok_b"]: who("sieht_b"), ids["dok_kreis"]: who("konten")})


def test_drone_and_media_lists(world) -> None:
    # Fremde Drohnen sind während des gemeinsamen Einsatzes sichtbar.
    joint = who("einsatz_sehen")
    _expect(world, "/dashboard/status", lambda data: [item["id"] for item in data["sources"]], {
        "b1": joint, "a1": joint, "frei": who("konten"),
        "b2": who("sieht_b"), "c1": who("bedient_c"),
    })
    _expect(world, "/dashboard/status",
            lambda data: [item["id"] for item in data["sources"] if item.get("can_capture")],
            {"b1": who("bedient_b"), "a1": who("bedient_a"), "frei": who("server")})
    _expect(world, "/api/drones/sources", lambda data: [item["id"] for item in data["sources"]],
            {"b1": who("sieht_b"), "frei": who("super")})
    _expect(world, "/media/files", lambda data: [item["name"] for item in data],
            {B1: who("bedient_b"), FREI: who("server")})
    _expect(world, "/media/files", lambda data: [item["name"] for item in data if item["can_delete"]],
            {B1: who("leitet_b"), FREI: who("server")})
    for url in ("/recording/files", "/snapshot/files"):
        name = B1 if url.startswith("/recording") else SNAP
        _expect(world, url, lambda data: [item["name"] for item in data], {name: who("bedient_b")})
    _expect(world, "/guest-links", lambda data: [item["id"] for item in data["links"]],
            {world.ids["gastlink"]: who("bedient_b"), world.ids["gastlink_frei"]: who("server")})


def test_drone_history_follows_the_visible_drones(world) -> None:
    _expect(world, "/api/drones/history",
            lambda data: [key for key, entries in data["sources"].items() if entries],
            {"b1": who("sieht_b"), "a1": who("bedient_a")})


def test_internal_addresses_are_only_for_district_admins(world) -> None:
    allowed = set()
    for persona in who("leitet_b"):
        world.reset()
        browser = world.client(persona)
        body = browser.get("/config/").json()["sources"]
        body.append({"id": "intern", "name": "Intern", "type": "rtsp",
                     "url": "rtsp://127.0.0.1/x", "organization_id": world.ids["b"]})
        response = browser.put("/config/sources", json=body)
        assert response.status_code in (200, 422), response.text[:200]
        if response.status_code == 200:
            allowed.add(persona)
    assert allowed == set(who("server"))


def test_server_log_and_mail_settings_are_for_the_superadmin(world, monkeypatch) -> None:
    from open_bos_stream.core import container

    stored = container.config.model_copy(deep=True)
    stored.notifications.recipients = ["leitung@example.test"]
    monkeypatch.setattr(container.config_loader, "load", lambda: stored.model_copy(deep=True))
    _expect(world, "/dashboard/status", lambda data: ["log"] if "server_events" in data else [],
            {"log": who("super")})
    _expect(world, "/config/",
            lambda data: ["mail"] if data["notifications"].get("recipients") else [],
            {"mail": who("super")})


def test_guest_sees_only_the_shared_drone(world) -> None:
    browser = world.client("gast")
    for source_id, status in (("b1", 200), ("a1", 403), ("frei", 403)):
        response = browser.post(f"/dashboard/sources/{source_id}/fullscreen")
        assert response.status_code == status, source_id
    assert browser.get("/api/incidents").status_code == 403


def test_device_lists(world) -> None:
    serials = lambda data: [item["serial"] for item in data["devices"]]  # noqa: E731
    _expect(world, "/api/dji/devices", serials,
            {"DB": who("sieht_b"), "RCB00001": who("sieht_b"), "DNEU": who("ab_admin")})
    _expect(world, "/api/dji/devices",
            lambda data: [item["serial"] for item in data["devices"] if item["can_manage"]],
            {"DB": who("leitet_b"), "RCB00001": who("leitet_b"), "DNEU": who("ab_admin")})


def test_configuration_hides_foreign_secrets_and_keeps_foreign_drones(world) -> None:
    from open_bos_stream.api import config as config_api

    # Gespeichert wird, was die Oberfläche bekommen hat (b1 umbenannt).
    renamed, complete = set(), {}
    for persona in who("ab_admin"):
        world.reset()
        config_api.applied_candidate = None
        browser = world.client(persona)
        body = browser.get("/config/").json()["sources"]
        shown = {item["id"] for item in body}
        assert ("c1" in shown) == (persona in who("leitet_c")), persona
        # Fremde Drohnen kommen gekürzt an (ohne Zugangsdaten).
        complete[persona] = {item["id"] for item in body if not item.get("redacted")}
        for item in body:
            if item["id"] == "b1":
                item["name"] = "Umbenannt"
        response = browser.put("/config/sources", json=body)
        assert response.status_code == 200, (persona, response.text[:200])
        candidate = config_api.applied_candidate
        names = {item.id: item.name for item in candidate.sources}
        if names["b1"] == "Umbenannt":
            renamed.add(persona)
        # Fremde und unsichtbare Drohnen gehen beim Speichern nicht verloren.
        assert set(names) == {"a1", "a2", "b1", "b2", "c1", "frei"}, persona
    assert renamed == set(who("leitet_b"))
    for source_id, owners in (("a1", who("aadmin", "sg", "server")), ("b1", who("leitet_b"))):
        assert {persona for persona, items in complete.items() if source_id in items} == set(owners)


def test_organisation_flags_users_and_audit(world) -> None:
    ids = world.ids
    flags = lambda key: lambda data: [item["id"] for item in data["organizations"] if item[key]]  # noqa: E731
    _expect(world, ORGS, flags("can_admin"), {ids["b"]: who("leitet_b"), ids["a"]: who("aadmin", "sg", "server")})
    _expect(world, ORGS, flags("can_edit"), {ids["b"]: who("server"), ids["a"]: who("sg", "server")})
    _expect(world, USERS, lambda data: [item["username"] for item in data["users"]],
            {"b-opfer": who("leitet_b"), "a-team": who("aadmin", "sg", "server")})
    _expect(world, USERS, lambda data: [item["username"] for item in data["users"] if item["manageable"]],
            {"b-opfer": who("leitet_b"), "doppelt": who("server")})
    _expect(world, "/api/org/audit", lambda data: [item["organization_id"] for item in data["entries"]],
            {ids["b"]: who("leitet_b")})


def test_own_account_may_keep_qualifications(world) -> None:
    org = world.auth.ready()
    for persona, username in ACCOUNTS.items():
        own = org.user_by_username(username)["id"]
        response = world.client(persona).post(f"{USERS}/{own}/qualifications", json={"kind": "a2"})
        assert response.status_code == 200, persona


def test_push_events_for_the_server_are_for_district_admins(world) -> None:
    events = _listed(world, "/api/push", lambda data: [item["key"] for item in data["events"]])
    common = set.intersection(*events.values())
    extra = {persona for persona, items in events.items() if items - common}
    assert extra == set(who("server"))
