from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from open_bos_stream.auth.guest_access import can_see_source
from open_bos_stream.auth.guest_links import GuestLinkStore
from open_bos_stream.incidents.service import IncidentService, IncidentAccessError, IncidentError
from open_bos_stream.notifications.monitor import Notice
from open_bos_stream.notifications.push_service import PushService
from open_bos_stream.org.service import OrgError
from tests.test_organizations import PASSWORD, auth, build, session, source  # noqa: F401
from tests.service_binding import bind_auth


@pytest.fixture
def setup(auth):  # noqa: F811
    ids = build(auth)
    return SimpleNamespace(auth=auth, ids=ids, incidents=IncidentService(auth.org))


def create(setup, username: str = "b-team", **extra):
    values = {"lead_organization_id": setup.ids["b"], "alarm_at": "2026-11-26T14:32", "keyword": "TH Person vermisst"}
    values.update(extra)
    return setup.incidents.create(session(setup.auth, username), **values)


# ----------------------------------------------------------------------
# Kennung
# ----------------------------------------------------------------------


def test_code_is_date_and_alarm_time_with_suffix_on_collision(setup) -> None:
    first = create(setup)
    second = create(setup)
    assert first["code"] == "2026-11-26-1432"
    assert second["code"] == "2026-11-26-1432-2"

    changed = setup.incidents.update(session(setup.auth, "b-team"), second["id"], alarm_at="2026-11-26T15:05")
    assert changed["code"] == "2026-11-26-1505"
    assert any("Alarmzeit" in entry["text"] for entry in setup.incidents.log(second["id"]))


# ----------------------------------------------------------------------
# Rechte
# ----------------------------------------------------------------------


def test_only_drone_team_of_the_lead_may_create(setup) -> None:
    with pytest.raises(IncidentAccessError):
        create(setup, "b-zuschauer")
    with pytest.raises(IncidentAccessError):
        create(setup, "a-admin")  # andere Wehr
    assert create(setup, "kreis")["lead_organization_id"] == setup.ids["b"]


def test_involved_wehren_see_and_edit_the_incident(setup) -> None:
    incident = create(setup)
    a_admin = session(setup.auth, "a-admin")
    viewer = session(setup.auth, "b-zuschauer")

    assert setup.incidents.can_view(viewer, incident)
    assert not setup.incidents.can_edit(viewer, incident)
    assert not setup.incidents.can_view(a_admin, incident)
    assert setup.incidents.can_view(session(setup.auth, "kreis"), incident)

    incident = setup.incidents.add_organization(session(setup.auth, "b-team"), incident["id"], setup.ids["a"])
    assert setup.incidents.can_view(a_admin, incident)
    assert setup.incidents.can_edit(a_admin, incident)
    # Beteiligte dürfen nicht abschließen oder löschen.
    assert not setup.incidents.can_administer(a_admin, incident)
    assert [item["id"] for item in setup.incidents.visible(a_admin)] == [incident["id"]]


def test_closed_incident_is_edited_only_by_lead_admins(setup) -> None:
    incident = create(setup)
    team = session(setup.auth, "b-team")
    setup.incidents.set_status(team, incident["id"], "ended")
    with pytest.raises(IncidentAccessError):
        setup.incidents.set_status(team, incident["id"], "closed")
    closed = setup.incidents.set_status(session(setup.auth, "kreis"), incident["id"], "closed")
    assert closed["status"] == "closed" and closed["ended_at"]
    with pytest.raises(IncidentAccessError):
        setup.incidents.add_note(team, incident["id"], "Nachtrag")


def test_organization_with_incidents_cannot_be_deleted(setup) -> None:
    org = setup.auth.ready()
    extra = org.create_organization(name="OF C", kind="ortsfeuerwehr", parent_id=1)["id"]
    incident = create(setup)
    setup.incidents.add_organization(session(setup.auth, "b-team"), incident["id"], extra)
    with pytest.raises(OrgError, match="archivieren"):
        org.delete_organization(extra)


# ----------------------------------------------------------------------
# Drohnen anderer Wehren im gemeinsamen Einsatz
# ----------------------------------------------------------------------


def test_involved_wehr_sees_foreign_drone_only_while_incident_runs(setup) -> None:
    drone = source("b1", setup.ids["b"])
    team = session(setup.auth, "b-team")
    incident = create(setup)
    setup.incidents.add_source(team, incident["id"], drone)

    assert not can_see_source(session(setup.auth, "a-admin"), drone)
    setup.incidents.add_organization(team, incident["id"], setup.ids["a"])
    a_admin = session(setup.auth, "a-admin")
    assert a_admin["incident_source_ids"] == ["b1"]
    assert can_see_source(a_admin, drone)

    setup.incidents.set_status(team, incident["id"], "ended")
    assert not can_see_source(session(setup.auth, "a-admin"), drone)
    assert setup.incidents.sources(incident["id"])[0]["removed_at"]


def test_recording_sources_follow_running_incidents(setup) -> None:
    service = setup.incidents
    assert service.recording_source_ids() == set()
    incident = create(setup)
    user = session(setup.auth, "b-team")
    service.add_source(user, incident["id"], source("b1", setup.ids["b"]))
    assert service.recording_source_ids() == {"b1"}
    service.set_status(user, incident["id"], "ended")
    assert service.recording_source_ids() == set()


def test_incident_media_matches_drones_and_time_window(setup) -> None:
    team = session(setup.auth, "b-team")
    incident = create(setup, alarm_at="2026-11-26T14:00")
    setup.incidents.add_source(team, incident["id"], source("b1", setup.ids["b"]))
    stamp = setup.incidents.sources(incident["id"])[0]["added_at"]
    from datetime import datetime, timedelta

    added = datetime.fromisoformat(stamp)
    inside = (added + timedelta(seconds=30)).strftime("%Y%m%d_%H%M%S")
    before = (added - timedelta(hours=2)).strftime("%Y%m%d_%H%M%S")
    items = [
        {"type": "snapshot", "name": f"snapshot_b1_{inside}.jpg", "size": 1, "modified": 0, "protected": False},
        {"type": "recording", "name": f"recording_b1_{before}.mp4", "size": 1, "modified": 0, "protected": False},
        {"type": "recording", "name": f"recording_andere_{inside}.mp4", "size": 1, "modified": 0, "protected": False},
    ]
    media = setup.incidents.media(setup.incidents.get(incident["id"]), items)
    assert [item["name"] for item in media] == [f"snapshot_b1_{inside}.jpg"]


# ----------------------------------------------------------------------
# Personen
# ----------------------------------------------------------------------


def test_participants_with_and_without_account(setup) -> None:
    team = session(setup.auth, "b-team")
    incident = create(setup)
    candidates = {item["name"] for item in setup.incidents.candidates(incident)}
    assert "b-zuschauer" in candidates and "a-admin" not in candidates

    viewer_id = session(setup.auth, "b-zuschauer")["user_id"]
    pilot = setup.incidents.add_participant(team, incident["id"], role="fernpilot", user_id=viewer_id)
    assert pilot["warning"] == "Kein gültiger Fernpilotennachweis hinterlegt."

    setup.auth.ready().add_qualification(viewer_id, kind="a2")
    assert setup.incidents.participants(incident["id"])[0]["warning"] == ""

    guest = setup.incidents.add_participant(team, incident["id"], role="luftraumbeobachter", name="Max Muster")
    assert guest["user_id"] is None and guest["name"] == "Max Muster"

    foreign = session(setup.auth, "a-admin")["user_id"]
    with pytest.raises(IncidentError):
        setup.incidents.add_participant(team, incident["id"], role="fernpilot", user_id=foreign)


# ----------------------------------------------------------------------
# Einsatz-Gastlinks und Push
# ----------------------------------------------------------------------


def test_incident_guest_link_follows_drones_and_ends_with_incident(setup, tmp_path: Path) -> None:
    store = GuestLinkStore(tmp_path / "guest_links.json")
    setup.auth.guest_links = store
    team = session(setup.auth, "b-team")
    incident = create(setup)
    link, _token = store.create(label="Leitstelle", source_ids=[], hours=4, created_by="b-team", incident_id=incident["id"])
    guest_token = setup.auth.create_guest_token(link)

    assert setup.auth.verify_token(guest_token)["source_ids"] == []
    setup.incidents.add_source(team, incident["id"], source("b1", setup.ids["b"]))
    guest = setup.auth.verify_token(guest_token)
    assert guest["source_ids"] == ["b1"] and guest["incident_id"] == incident["id"]

    setup.incidents.set_status(team, incident["id"], "ended")
    assert setup.auth.verify_token(guest_token) is None


def test_push_for_new_incident_goes_to_those_who_see_it(setup, tmp_path: Path) -> None:
    from tests.test_push import Device, FakePost

    push = PushService(SimpleNamespace(sources=[]), setup.auth, key_file=tmp_path / "k", post=FakePost())
    for username in ("b-zuschauer", "a-admin", "kreis"):
        data = Device(f"https://fcm.googleapis.com/fcm/send/{username}").json()
        push.subscribe(session(setup.auth, username), endpoint=data["endpoint"],
                       p256dh=data["keys"]["p256dh"], auth=data["keys"]["auth"])
    incident = create(setup)
    notice = Notice(event="incident_started", subject="Einsatz", body="x", incident_id=incident["id"])

    owners = {setup.auth.ready().user_by_id(item["user_id"])["username"] for item in push.recipients(notice)}
    assert owners == {"b-zuschauer", "kreis"}


# ----------------------------------------------------------------------
# Schnittstelle
# ----------------------------------------------------------------------


@pytest.fixture
def api(auth, tmp_path: Path, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    from open_bos_stream.api import incidents as incidents_api
    from open_bos_stream.core import container
    from open_bos_stream.core.event_log import ServerEventLog
    from open_bos_stream.main import app

    real = container.auth_service
    bind_auth(monkeypatch, auth)
    store = GuestLinkStore(tmp_path / "guest_links.json")
    monkeypatch.setattr(real, "guest_links", store)
    monkeypatch.setattr(incidents_api, "guest_link_store", store)
    from open_bos_stream.api import guest as guest_api

    monkeypatch.setattr(guest_api, "guest_link_store", store)
    monkeypatch.setattr(guest_api, "server_event_log", ServerEventLog(None))
    monkeypatch.setattr(incidents_api, "server_event_log", ServerEventLog(None))
    monkeypatch.setattr(incidents_api, "capture_weather", lambda *args, **kwargs: False)
    monkeypatch.setattr(incidents_api.push_service, "enqueue", lambda notice: True)
    ids = build(real)
    drone = source("b1", ids["b"])
    monkeypatch.setattr(incidents_api.config, "sources", [drone])
    client = TestClient(app)

    def login(username: str) -> None:
        client.cookies.clear()
        client.cookies.set(real.COOKIE_NAME, real.create_token(real.authenticate(username, PASSWORD)))

    client.login = login
    client.ids = ids
    return client


def test_incident_api_flow(api) -> None:
    api.login("b-zuschauer")
    assert api.get("/api/incidents").json()["lead_options"] == []
    assert api.post("/api/incidents", json={"lead_organization_id": api.ids["b"]}).status_code == 403

    api.login("b-team")
    created = api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"],
        "alarm_at": "2026-11-26T14:32",
        "keyword": "TH Person vermisst",
        "address": "Waldweg 1, Hagen",
        "source_ids": ["b1"],
    })
    assert created.status_code == 200
    incident_id = created.json()["incident"]["id"]

    detail = api.get(f"/api/incidents/{incident_id}").json()
    assert detail["can"] == {"edit": True, "administer": False, "guest_links": True}
    assert [item["source_id"] for item in detail["sources"]] == ["b1"]
    assert detail["available_sources"] == []

    link = api.post(f"/api/incidents/{incident_id}/guest-links", json={"label": "Polizei", "hours": 4})
    assert link.status_code == 200 and "/g/" in link.json()["url"]

    report = api.get(f"/api/incidents/{incident_id}/report")
    assert report.status_code == 200
    assert "2026-11-26-1432" in report.text and "Waldweg 1, Hagen" in report.text

    ended = api.post(f"/api/incidents/{incident_id}/status", json={"status": "ended"})
    assert ended.json()["incident"]["status"] == "ended"
    assert ended.json()["guest_links"][0]["active"] is False

    assert api.delete(f"/api/incidents/{incident_id}").status_code == 403
    api.login("a-admin")
    assert api.get(f"/api/incidents/{incident_id}").status_code == 404
    api.login("kreis")
    assert api.delete(f"/api/incidents/{incident_id}").status_code == 200


def test_exercise_is_marked_everywhere(setup) -> None:
    incident = create(setup, exercise=True)
    assert incident["exercise"] is True
    assert setup.incidents.log(incident["id"])[0]["text"].startswith("Übung angelegt")

    team = session(setup.auth, "b-team")
    real = setup.incidents.update(team, incident["id"], exercise=False)
    assert real["exercise"] is False
    assert setup.incidents.log(incident["id"])[-1]["text"] == "Als Realeinsatz gekennzeichnet"


def test_exercise_report_and_push_subject(api, monkeypatch) -> None:
    from open_bos_stream.api import incidents as incidents_api

    sent = []
    monkeypatch.setattr(incidents_api.push_service, "enqueue", sent.append)
    api.login("b-team")
    created = api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"], "keyword": "Flächensuche", "exercise": True,
    }).json()["incident"]
    assert created["exercise"] is True
    assert sent[0].subject == "Übung: Flächensuche"
    report = api.get(f"/api/incidents/{created['id']}/report").text
    assert "Übungsbericht" in report and "ÜBUNG – kein Realeinsatz" in report
    assert api.get(f"/api/incidents/{created['id']}/map").json()["exercise"] is True


# ----------------------------------------------------------------------
# Sicherheits-Update 0.25.1
# ----------------------------------------------------------------------


def test_foreign_incident_drone_is_visible_without_secrets(setup) -> None:
    from open_bos_stream.api.config import fetches_internal_address, visible_config_sources
    from open_bos_stream.core.models import SourceConfig

    own = SourceConfig(id="a1", name="Drohne A", type="rtmp", organization_id=setup.ids["a"])
    foreign = SourceConfig(
        id="b1", name="Drohne B", type="rtmp", organization_id=setup.ids["b"],
        publish_password="geheim-passwort",
    )
    camera = SourceConfig(
        id="kamera", name="Kamera", type="rtsp", organization_id=setup.ids["b"],
        url="rtsp://nutzer:pass@203.0.113.5/live",
    )
    team = session(setup.auth, "b-team")
    incident = create(setup)
    setup.incidents.add_source(team, incident["id"], foreign)
    setup.incidents.add_source(team, incident["id"], camera)
    setup.incidents.add_organization(team, incident["id"], setup.ids["a"])

    visible = {item.id: item for item in visible_config_sources(session(setup.auth, "a-admin"), [own, foreign, camera])}
    assert visible["a1"].publish_token == own.publish_token
    assert visible["b1"].publish_token is None and visible["b1"].model_extra["publish_password"] is None
    assert visible["kamera"].url == "rtsp://***@203.0.113.5/live"
    # Admins der eigenen Wehr sehen weiterhin alles.
    assert visible_config_sources(session(setup.auth, "kreis"), [foreign])[0].publish_token == foreign.publish_token

    internal = SourceConfig(id="x", name="X", type="http", url="http://127.0.0.1:9997/v3/config/global/get")
    assert fetches_internal_address(internal)
    assert fetches_internal_address(SourceConfig(id="y", name="Y", type="rtsp", url="rtsp://192.168.1.10/live"))
    assert not fetches_internal_address(SourceConfig(id="z", name="Z", type="rtsp", url="rtsp://9.9.9.9/live"))


def test_involved_wehr_cannot_take_over_the_lead(setup) -> None:
    incident = create(setup)
    team = session(setup.auth, "b-team")
    setup.incidents.add_organization(team, incident["id"], setup.ids["a"])
    with pytest.raises(IncidentAccessError):
        setup.incidents.update(session(setup.auth, "a-admin"), incident["id"], lead_organization_id=setup.ids["a"])
    # Auch das Drohnenteam der führenden Wehr übergibt nicht.
    with pytest.raises(IncidentAccessError):
        setup.incidents.update(team, incident["id"], lead_organization_id=setup.ids["a"])
    moved = setup.incidents.update(session(setup.auth, "kreis"), incident["id"], lead_organization_id=setup.ids["a"])
    assert moved["lead_organization_id"] == setup.ids["a"]


def test_cached_permissions_follow_changes_immediately(setup) -> None:
    from open_bos_stream.core.models import SourceConfig

    foreign = SourceConfig(id="b1", name="Drohne B", type="rtmp", organization_id=setup.ids["b"])
    team = session(setup.auth, "b-team")
    incident = create(setup)
    setup.incidents.add_source(team, incident["id"], foreign)
    assert session(setup.auth, "a-admin")["incident_source_ids"] == []
    setup.incidents.add_organization(team, incident["id"], setup.ids["a"])
    # Ohne Wartezeit: Der Änderungszähler macht den Cache ungültig.
    assert session(setup.auth, "a-admin")["incident_source_ids"] == ["b1"]
    setup.incidents.set_status(team, incident["id"], "ended")
    assert session(setup.auth, "a-admin")["incident_source_ids"] == []


def test_weather_capture_keeps_earlier_values(api) -> None:
    from open_bos_stream.api import incidents as incidents_api

    api.login("b-team")
    incident_id = api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"],
        "keyword": "F Wald",
    }).json()["incident"]["id"]
    from open_bos_stream.core import container

    service = container.incident_service

    for wind, time in ((3.5, "2026-11-26T14:35"), (9.0, "2026-11-26T16:10")):
        service.set_weather(incident_id, {
            "captured_at": time,
            "current": {"wind_speed_ms": wind},
            "assessment": {"summary": "Flugbetrieb möglich"},
        }, "System")

    detail = api.get(f"/api/incidents/{incident_id}").json()
    assert detail["incident"]["weather"]["current"]["wind_speed_ms"] == 3.5
    assert [entry["current"]["wind_speed_ms"] for entry in detail["incident"]["weather_history"]] == [3.5, 9.0]
    texts = [entry["text"] for entry in detail["log"] if entry["kind"] == "weather"]
    assert any("Wind 3,5 m/s" in text for text in texts)
    assert any("Wind 9,0 m/s" in text for text in texts)

    report = api.get(f"/api/incidents/{incident_id}/report").text
    assert "Erste Erfassung" in report and "Erneute Erfassung" in report
    assert "3.5 m/s" in report and "9.0 m/s" in report


def test_weather_stored_before_history_is_kept() -> None:
    from open_bos_stream.incidents.service import _weather_history

    assert _weather_history('{"captured_at": "x"}') == [{"captured_at": "x"}]
    assert _weather_history(None) == []
    assert _weather_history("kaputt") == []


def test_weather_follows_the_incident_of_the_own_unit(api, monkeypatch) -> None:
    from open_bos_stream.api import weather as weather_api

    monkeypatch.setattr(weather_api.weather_service, "report", lambda *args: {})
    api.login("b-team")
    created = api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"],
        "address": "Waldweg 1",
        "latitude": 53.5,
        "longitude": 9.6,
    })
    key = f"incident:{created.json()['incident']['id']}"

    report = api.get("/api/weather").json()
    assert report["automatic_place"] == key
    assert report["location"]["latitude"] == 53.5
    assert api.get("/api/weather?place=default").json()["location"]["key"] == "default"
    # Unbekannte Orte (z. B. beendeter Einsatz) führen zur automatischen Wahl.
    assert api.get("/api/weather?place=incident:999").json()["location"]["key"] == key


def test_only_the_lead_removes_other_wehren_and_their_drones(setup) -> None:
    incident = create(setup)
    lead = session(setup.auth, "b-team")
    setup.incidents.add_organization(lead, incident["id"], setup.ids["a"])
    setup.incidents.add_source(lead, incident["id"], source("b1", setup.ids["b"]))
    involved = session(setup.auth, "a-admin")

    with pytest.raises(IncidentAccessError):
        setup.incidents.remove_source(involved, incident["id"], "b1", organization_id=setup.ids["b"])
    # Drohne ohne Wehr (z. B. inzwischen gelöscht): nur die führende Wehr.
    with pytest.raises(IncidentAccessError):
        setup.incidents.remove_source(involved, incident["id"], "b1")
    assert not setup.incidents.can_remove_unit(involved, setup.incidents.get(incident["id"]), setup.ids["b"])

    setup.incidents.add_source(involved, incident["id"], source("a1", setup.ids["a"]))
    setup.incidents.remove_source(involved, incident["id"], "a1", organization_id=setup.ids["a"])
    setup.incidents.remove_source(lead, incident["id"], "b1", organization_id=setup.ids["b"])
    with pytest.raises(IncidentAccessError):
        setup.incidents.remove_organization(involved, incident["id"], setup.ids["a"])
    left = setup.incidents.remove_organization(lead, incident["id"], setup.ids["a"])
    assert not setup.incidents.can_view(involved, left)


def test_involved_wehr_cannot_remove_itself(api) -> None:
    api.login("b-team")
    incident = api.post("/api/incidents", json={"lead_organization_id": api.ids["b"]}).json()["incident"]
    url = f"/api/incidents/{incident['id']}/organizations"
    assert api.post(url, json={"organization_id": api.ids["a"]}).status_code == 200

    api.login("a-admin")
    detail = api.get(f"/api/incidents/{incident['id']}").json()
    assert [entry["can_remove"] for entry in detail["incident"]["involved"]] == [False]
    assert api.delete(f"{url}/{api.ids['a']}").status_code == 403

    api.login("b-team")
    assert api.delete(f"{url}/{api.ids['a']}").status_code == 200


def test_drone_team_captures_only_own_drones(setup) -> None:
    from fastapi import HTTPException

    from open_bos_stream.auth.media_access import require_capture_access

    config = SimpleNamespace(sources=[source("a1", setup.ids["a"]), source("b1", setup.ids["b"]), source("frei", None)])
    team = session(setup.auth, "b-team")
    require_capture_access(team, "b1", config)
    for username, source_id in (("b-team", "a1"), ("b-team", "frei"), ("b-team", "fehlt"), ("b-zuschauer", "b1")):
        with pytest.raises(HTTPException):
            require_capture_access(session(setup.auth, username), source_id, config)
    for source_id in ("a1", "frei"):
        require_capture_access(session(setup.auth, "kreis"), source_id, config)


def test_status_marks_drones_the_account_may_capture(setup, monkeypatch) -> None:
    from open_bos_stream.api import dashboard

    monkeypatch.setattr(
        dashboard.runtime_config, "sources",
        [source("a1", setup.ids["a"]), source("b1", setup.ids["b"])],
    )
    data = {"sources": [{"id": "a1"}, {"id": "b1"}]}
    marked = dashboard.with_capture_rights(data, session(setup.auth, "b-team"))
    assert [item["can_capture"] for item in marked["sources"]] == [False, True]
    assert dashboard.with_capture_rights(data, session(setup.auth, "b-zuschauer")) is data


def test_involvement_of_wehren_is_documented_with_periods(setup) -> None:
    incident = create(setup)
    lead = session(setup.auth, "b-team")
    a = setup.ids["a"]
    setup.incidents.add_organization(lead, incident["id"], a)
    removed = setup.incidents.remove_organization(lead, incident["id"], a)
    assert removed["organization_ids"] == [setup.ids["b"]]
    assert not setup.incidents.can_view(session(setup.auth, "a-admin"), removed)

    # Erneut beteiligt: neuer Zeitraum, der alte bleibt stehen.
    again = setup.incidents.add_organization(lead, incident["id"], a)
    assert [entry["organization_id"] for entry in again["involved"]] == [a]
    history = setup.incidents.organization_history(incident["id"])
    assert [bool(entry["removed_at"]) for entry in history] == [True, False]
    assert history[0]["removed_by"]


def test_report_lists_former_wehren(api) -> None:
    api.login("b-team")
    incident = api.post("/api/incidents", json={"lead_organization_id": api.ids["b"]}).json()["incident"]
    base = f"/api/incidents/{incident['id']}"
    api.post(f"{base}/organizations", json={"organization_id": api.ids["a"]})
    detail = api.delete(f"{base}/organizations/{api.ids['a']}").json()
    assert detail["incident"]["involved"] == []
    entry, = detail["organization_history"]
    assert entry["removed_at"] and not entry["became_lead"]
    report = api.get(f"{base}/report").text
    assert "Beteiligte Wehren" in report and entry["name"] in report


def test_migration_keeps_involved_wehren(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from open_bos_stream.db.database import MIGRATIONS, Database

    database = Database(tmp_path / "alt.db")
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))

    def run(action, revision: str) -> None:
        with database.engine.begin() as connection:
            config.attributes["connection"] = connection
            action(config, revision)

    def rows() -> list:
        with database.engine.connect() as connection:
            return [tuple(row) for row in connection.execute(text(
                "SELECT incident_id, organization_id, added_at FROM incident_organizations"
            ))]

    run(command.upgrade, "0008_multiple_roles")
    with database.engine.begin() as connection:
        # Nur die Beteiligung zählt hier; Einsatz und Wehr dürfen fehlen.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.exec_driver_sql(
            "INSERT INTO incident_organizations (incident_id, organization_id, added_at, added_by) "
            "VALUES (1, 2, '2026-11-26T14:32', 'x')"
        )
    expected = [(1, 2, "2026-11-26T14:32")]
    run(command.upgrade, "head")
    assert rows() == expected
    run(command.downgrade, "0008_multiple_roles")
    assert rows() == expected


def test_audit_log_names_accounts_by_username(setup) -> None:
    """Audit-Protokoll: immer der Benutzername, auch bei gesetztem Anzeigenamen.

    Einsatztagebuch und Dokumente zeigen weiter den Anzeigenamen.
    """

    from open_bos_stream.checklists.service import ChecklistService

    org = setup.auth.org
    kreis = org.user_by_username("kreis")
    org.update_user(kreis["id"], display_name="Kreisbrandmeister Muster")
    admin = session(setup.auth, "kreis")
    assert admin["display_name"] == "Kreisbrandmeister Muster"

    ChecklistService(setup.incidents).create_template(admin, title="Vor dem Start")
    incident = create(setup)
    setup.incidents.delete(admin, incident["id"])

    entries = {item["action"]: item for item in org.audit_entries()}
    assert entries["Checklisten-Vorlage angelegt"]["actor"] == "kreis"
    assert entries["Einsatz gelöscht"]["actor"] == "kreis"
