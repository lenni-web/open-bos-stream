from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from open_bos_stream.core import container
from open_bos_stream.db.schema import drone_records
from open_bos_stream.dji.config import load_config, public_addresses
from open_bos_stream.dji.service import DroneService, utc_now
from open_bos_stream.dji.telemetry import extract, parse_topic
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError
from tests.test_incidents import api, create, setup  # noqa: F401
from tests.test_organizations import auth, session  # noqa: F401


RC = "RC0001"
DRONE = "UAV0001"


class Clock:
    def __init__(self) -> None:
        self.now = utc_now()

    def __call__(self):
        return self.now

    def tick(self, **delta) -> None:
        self.now += timedelta(**delta)


def topology(service, children=((DRONE, 77, 1),)):
    return service.handle(f"sys/product/{RC}/status", json.dumps({
        "tid": "t1", "bid": "b1", "method": "update_topo",
        "data": {"type": 144, "sub_type": 0, "sub_devices": [
            {"sn": sn, "type": kind, "sub_type": sub} for sn, kind, sub in children
        ]},
    }))


def osd(service, serial=DRONE, **data):
    values = {"latitude": 53.5, "longitude": 9.5, "elevation": 40.0, "mode_code": 3,
              "battery": {"capacity_percent": 80}, "unbekanntes_feld": {"bleibt": True}}
    values.update(data)
    return service.handle(f"thing/product/{serial}/osd", json.dumps({"gateway": RC, "data": values}))


def records(service, incident_id) -> int:
    with service.org.db.engine.connect() as connection:
        return connection.execute(
            select(func.count()).select_from(drone_records)
            .where(drone_records.c.incident_id == incident_id)
        ).scalar_one()


def claim(setup, service, organization="b") -> None:  # noqa: F811
    service.update_device(session(setup.auth, "kreis"), DRONE, name="Florian 1",
                          organization_id=setup.ids[organization])


def test_topic_and_values() -> None:
    assert parse_topic("thing/product/ABC123/osd") == ("ABC123", "osd")
    assert parse_topic("thing/product/../osd") is None
    assert parse_topic("andere/product/ABC/osd") is None
    assert "latitude" not in extract({"latitude": 0, "longitude": 0})
    assert extract({"capacity_percent": 55}) == {"battery": 55}
    assert extract({"latitude": "53", "elevation": True}) == {}


def test_topology_is_answered_and_registers_devices(setup) -> None:  # noqa: F811
    service = DroneService(setup.incidents)
    replies = topology(service)

    assert replies[0][0] == f"sys/product/{RC}/status_reply"
    answer = json.loads(replies[0][1])
    assert answer["tid"] == "t1" and answer["data"] == {"result": 0}
    assert service.device(DRONE)["model"] == "DJI Mavic 3T"
    assert service.device(DRONE)["gateway_serial"] == RC
    assert service.device(RC)["kind"] == "controller"
    # Neue Geräte sehen nur Admins, bis eine Wehr sie übernimmt.
    assert service.devices(session(setup.auth, "b-zuschauer")) == []
    assert len(service.devices(session(setup.auth, "kreis"))) == 2


def test_broken_messages_are_ignored(setup) -> None:  # noqa: F811
    service = DroneService(setup.incidents)
    for payload in (b"\xff", "kein json", "[1]", "x" * 300_000):
        assert service.handle(f"thing/product/{DRONE}/osd", payload) == []
    assert service.device(DRONE) is None


def test_all_data_is_recorded_with_the_only_running_incident(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    incident = create(setup, alarm_at=None)

    osd(service)
    osd(service, serial=RC, capacity_percent=60, battery=None)

    assert [item["serial"] for item in service.assignments(incident["id"])] == [DRONE]
    lines = [json.loads(line) for line in service.export_jsonl(incident["id"])]
    assert [line["serial"] for line in lines][-2:] == [DRONE, RC]
    assert lines[-2]["payload"]["data"]["unbekanntes_feld"] == {"bleibt": True}
    csv = "".join(service.export_csv(incident["id"]))
    assert "Florian 1" in csv and "Manueller Flug" in csv
    summary = {item["serial"]: item for item in service.summary(incident["id"])}
    assert summary[DRONE]["max_elevation"] == 40.0 and summary[DRONE]["min_battery"] == 80
    assert any("aufgezeichnet" in entry["text"] for entry in setup.incidents.log(incident["id"]))


def test_assignment_backfills_since_alarm_and_stops_with_incident(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    clock.tick(hours=-2)
    osd(service)  # Übungsflug lange vor dem Alarm
    clock.tick(hours=2)
    first = create(setup, alarm_at=None)
    second = create(setup, alarm_at=None, keyword="Zweiter Einsatz")
    clock.tick(seconds=5)
    osd(service)  # zwei laufende Einsätze: keine automatische Zuordnung
    assert records(service, first["id"]) == 0

    team = session(setup.auth, "b-team")
    service.assign(team, first["id"], DRONE)
    assert records(service, first["id"]) >= 1
    with pytest.raises(IncidentError):
        service.assign(team, second["id"], DRONE)
    count = records(service, first["id"])
    csv_rows = "".join(service.export_csv(first["id"])).strip().splitlines()
    assert len(csv_rows) == 2  # Kopf und nur die Meldung seit Alarm

    setup.incidents.set_status(team, first["id"], "ended")
    assert not service.assignments(first["id"])[0]["active"]
    osd(service)
    assert records(service, first["id"]) == count


def test_released_drone_is_not_assigned_again(setup) -> None:  # noqa: F811
    service = DroneService(setup.incidents)
    topology(service)
    claim(setup, service)
    incident = create(setup, alarm_at=None)
    osd(service)
    service.release(session(setup.auth, "b-team"), incident["id"], DRONE)
    count = records(service, incident["id"])
    osd(service)
    assert records(service, incident["id"]) == count
    assert not service.assignments(incident["id"])[0]["active"]


def test_unassigned_data_expires_but_incident_data_stays(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    incident = create(setup, alarm_at=None)
    clock.tick(seconds=1)
    osd(service)
    kept = records(service, incident["id"])
    service.release(session(setup.auth, "b-team"), incident["id"], DRONE)
    osd(service)
    clock.tick(hours=25)
    service.purge()
    assert records(service, None) == 0
    assert records(service, incident["id"]) == kept


def test_blocked_devices_and_rights(setup) -> None:  # noqa: F811
    service = DroneService(setup.incidents)
    topology(service)
    claim(setup, service)
    incident = create(setup, alarm_at=None)
    with pytest.raises(LookupError):
        service.assign(session(setup.auth, "a-admin"), incident["id"], DRONE)
    with pytest.raises(IncidentAccessError):
        service.update_device(session(setup.auth, "b-team"), DRONE, name="x")
    service.update_device(session(setup.auth, "kreis"), DRONE, blocked=True)
    before = records(service, None)
    osd(service)
    assert records(service, None) == before and records(service, incident["id"]) == 0


def test_live_positions_and_shared_locations_expire(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    incident = create(setup, alarm_at=None)
    osd(service)
    osd(service, serial=RC, latitude=53.51)
    team = session(setup.auth, "b-team")
    service.share_location(team, incident["id"], 53.4, 9.4, 12.3)

    state = service.positions(incident)
    assert state["drones"][0]["state"]["online"]
    assert state["drones"][0]["track"] == [[9.5, 53.5]]
    assert state["drones"][0]["controller"]["latitude"] == 53.51

    # Fernsteuerung ohne GPS: Der Akkustand kommt trotzdem an.
    osd(service, serial=RC, latitude=0, longitude=0, battery=None, capacity_percent=74)
    controller = service.positions(incident)["drones"][0]["controller"]
    assert controller["battery"] == 74
    assert state["persons"][0]["accuracy"] == 12
    assert service.positions(incident, after=state["last"])["drones"][0]["track"] == []

    clock.tick(minutes=3)
    state = service.positions(incident)
    assert state["persons"][0]["age"] == 180 and not state["drones"][0]["state"]["online"]
    clock.tick(minutes=3)
    assert service.positions(incident)["persons"] == []


def test_config_is_disabled_without_file(tmp_path) -> None:
    assert not load_config(tmp_path / "fehlt.yaml").enabled
    path = tmp_path / "dji.yaml"
    path.write_text("app_id: 1\napp_key: k\nlicense: l\npilot_username: pilot\n"
                    "pilot_password: p\npublic_port: '8883'\n", encoding="utf-8")
    config = load_config(path)
    assert config.licensed and not config.enabled
    assert public_addresses(config, "beispiel.de") == ["ssl://beispiel.de:8883"]
    assert config.public_address("beispiel.de") == "ssl://beispiel.de:8883"
    assert len(config.workspace()) == 36
    path.write_text("websocket_path: /mqtt\npublic_host: beispiel.de\n", encoding="utf-8")
    assert public_addresses(load_config(path), "x") == ["wss://beispiel.de:443/mqtt"]
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "scripts"
    assert "handle /mqtt {\n\t\treverse_proxy 127.0.0.1:9001" in (root / "Caddyfile.server").read_text()
    assert "listener 9001 127.0.0.1\nprotocol websockets" in (root / "configure-dji.sh").read_text()


def test_api_pilot_page_config_and_incident_data(api, monkeypatch, tmp_path) -> None:  # noqa: F811
    from open_bos_stream.dji.config import DjiConfig

    monkeypatch.setattr(container.dji, "load_config", lambda: DjiConfig(
        app_id="1", app_key="schluessel", license="lizenz", pilot_username="pilot", pilot_password="geheim",
    ))
    api.cookies.clear()
    page = api.get("/dji")
    assert page.status_code == 200 and "geheim" not in page.text and "schluessel" not in page.text
    assert api.get("/api/dji/pilot-config").status_code == 401
    api.login("b-zuschauer")
    assert api.get("/api/dji/pilot-config").status_code == 403
    api.login("b-team")
    config = api.get("/api/dji/pilot-config")
    assert config.json()["mqtt"]["password"] == "geheim"
    assert config.headers["cache-control"] == "no-store"

    incident_id = api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"], "keyword": "Suche",
    }).json()["incident"]["id"]
    service = container.dji.drones()
    topology(service)
    service.update_device(session_of_kreis(service), DRONE, organization_id=api.ids["b"])
    osd(service)

    assert api.get(f"/api/incidents/{incident_id}/drones").json()["drones"][0]["serial"] == DRONE
    detail = api.get(f"/api/incidents/{incident_id}").json()
    assert [(item["serial"], item["model"], item["active"]) for item in detail["dji_drones"]] == [
        (DRONE, "DJI Mavic 3T", True),
    ]
    listed = api.get("/api/incidents").json()["incidents"]
    assert next(item for item in listed if item["id"] == incident_id)["source_count"] == 1
    assert api.get(f"/api/incidents/{incident_id}/positions").json()["drones"][0]["track"]
    assert api.put(f"/api/incidents/{incident_id}/location",
                   json={"latitude": 53.4, "longitude": 9.4}).status_code == 200
    assert DRONE in api.get(f"/api/incidents/{incident_id}/telemetry.csv").text
    report = api.get(f"/api/incidents/{incident_id}/report").text
    assert "Aufgezeichnete Drohnendaten" in report and "(DJI Cloud)" in report
    live = api.get("/api/dji/live").json()
    assert live["drones"][0]["serial"] == DRONE and live["drones"][0]["track"] and live["last"]
    assert api.get(f"/api/dji/live?after={live['last']}").json()["drones"][0]["track"] == []
    # Einsatz-Gastlink: Drohnen ja, Personen und Pilotenstandort nein.
    link = api.post(f"/api/incidents/{incident_id}/guest-links", json={"label": "ELW", "hours": 1}).json()
    api.cookies.clear()
    api.get(link["url"])
    guest = api.get("/guest/incident-positions").json()
    assert guest["drones"][0]["serial"] == DRONE
    assert guest["persons"] == [] and guest["drones"][0]["controller"] is None
    assert api.get(f"/api/incidents/{incident_id}/telemetry.jsonl").status_code == 403

    api.login("a-admin")
    assert api.get(f"/api/incidents/{incident_id}/positions").status_code == 404
    assert api.get(f"/api/incidents/{incident_id}/telemetry.jsonl").status_code == 404
    assert api.get("/api/dji/live").json()["drones"] == []


def test_viewers_see_only_their_own_drones_without_secrets(api, monkeypatch) -> None:  # noqa: F811
    from tests.test_organizations import source

    monkeypatch.setattr(container.config, "sources",
                        [source("b1", api.ids["b"]), source("a1", api.ids["a"]), source("frei", None)])
    api.login("b-zuschauer")
    response = api.get("/api/drones/sources")
    sources = response.json()["sources"]
    assert len(sources) == 1 and set(sources[0]) == {"id", "name", "drone_type", "enabled", "organization_name"}
    assert "token" not in response.text and "rtmp://" not in response.text

    service = container.dji.drones()
    topology(service)
    service.update_device(session_of_kreis(service), DRONE, organization_id=api.ids["b"])
    devices = api.get("/api/dji/devices").json()["devices"]
    assert [(item["serial"], item["can_manage"]) for item in devices] == [(DRONE, False)]
    assert api.patch(f"/api/dji/devices/{DRONE}", json={"name": "x"}).status_code == 403
    page = api.get("/").text
    assert 'id="drone-source-list"' in page and 'id="source-settings"' not in page

    api.login("a-admin")
    assert DRONE not in [item["serial"] for item in api.get("/api/dji/devices").json()["devices"]]


def linked(setup, service, source_org="b", **changes):  # noqa: F811
    from tests.test_organizations import source

    topology(service)
    claim(setup, service)
    video = source("v1", setup.ids[source_org])
    service.source_lookup = lambda source_id: video if source_id == "v1" else None
    service.rtmp_host = lambda: "beispiel.de"
    sent: list = []
    service.publish = lambda topic, payload: sent.append((topic, json.loads(payload))) or True
    service.set_live(session(setup.auth, "kreis"), DRONE, source_id="v1", **changes)
    return video, sent


def reply(service, command: dict, result: int = 0) -> None:
    service.handle(f"thing/product/{RC}/services_reply", json.dumps(
        {"tid": command["tid"], "gateway": RC, "method": command["method"], "data": {"result": result}}))


def test_live_start_stop_and_recording_source(setup) -> None:  # noqa: F811
    service = DroneService(setup.incidents)
    video, sent = linked(setup, service)
    team = session(setup.auth, "b-team")
    osd(service)
    service.handle(f"thing/product/{RC}/state", json.dumps({"gateway": RC, "data": {"live_capacity": {
        "device_list": [{"sn": DRONE, "camera_list": [
            {"camera_index": "39-0-7", "video_list": [{"video_index": "normal-0"}]},
            {"camera_index": "67-0-0", "video_list": [{"video_index": "zoom-0"}]},
        ]}]}}}))

    service.start_live(team, DRONE)
    topic, command = sent[-1]
    assert topic == f"thing/product/{RC}/services" and command["method"] == "live_start_push"
    assert command["data"]["video_id"] == f"{DRONE}/67-0-0/zoom-0"
    assert command["data"]["url"].startswith("rtmp://beispiel.de:1935/v1")
    assert video.publish_token in command["data"]["url"]
    reply(service, command)
    assert service.devices(team)[0]["live"]["status"] == "live"
    # Die Empfangsadresse wird nirgends aufgezeichnet.
    with service.org.db.engine.connect() as connection:
        stored = " ".join(connection.execute(select(drone_records.c.payload)).scalars())
    assert video.publish_token not in stored

    service.stop_live(team, DRONE)
    assert sent[-1][1]["method"] == "live_stop_push"
    with pytest.raises(IncidentAccessError):
        service.start_live(session(setup.auth, "b-zuschauer"), DRONE)

    incident = create(setup, alarm_at=None)
    service.assign(team, incident["id"], DRONE)
    assert setup.incidents.active_source_ids(incident["id"]) == ["v1"]
    assert setup.incidents.recording_source_ids() == {"v1"}
    service.release(team, incident["id"], DRONE)
    assert setup.incidents.active_source_ids(incident["id"]) == []


def test_autostart_only_when_switched_on_and_in_incident(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    _, sent = linked(setup, service)
    team = session(setup.auth, "b-team")
    incident = create(setup, alarm_at=None)
    assert not [item for item in osd(service) if item[0].endswith("/services")]  # Autostart aus

    service.set_live(team, DRONE, autostart=True)
    commands = [json.loads(payload) for topic, payload in osd(service) if topic.endswith("/services")]
    assert [item["method"] for item in commands] == ["live_start_push"]
    assert commands[0]["data"]["video_id"] == f"{DRONE}/67-0-0/normal-0"
    assert not [item for item in osd(service) if item[0].endswith("/services")]  # läuft schon an
    reply(service, commands[0])

    # Von Hand gestoppt: in diesem Einsatz nicht erneut.
    service.stop_live(team, DRONE)
    clock.tick(seconds=90)
    assert not [item for item in osd(service) if item[0].endswith("/services")]

    service.set_live(team, DRONE, autostart=True)
    clock.tick(seconds=90)
    started = [json.loads(payload) for topic, payload in osd(service) if topic.endswith("/services")]
    reply(service, started[0])
    service.release(team, incident["id"], DRONE)
    stopped = [json.loads(payload) for topic, payload in osd(service) if topic.endswith("/services")]
    assert [item["method"] for item in stopped] == ["live_stop_push"]


def test_running_live_is_taken_over_after_restart(setup) -> None:  # noqa: F811
    """Nach einem Neustart sendet die Drohne weiter: nicht erneut starten."""

    service = DroneService(setup.incidents, Clock())
    video, _ = linked(setup, service)
    team = session(setup.auth, "b-team")
    create(setup, alarm_at=None)
    service.set_live(team, DRONE, autostart=True)
    asked: list = []
    service.media_ready = lambda path: asked.append(path) or True

    assert not [item for item in osd(service) if item[0].endswith("/services")]
    assert service.devices(team)[0]["live"]["status"] == "live"
    osd(service)
    assert asked == [video.id]  # nur einmal nachgefragt


def test_live_started_and_stopped_in_pilot(setup) -> None:  # noqa: F811
    """Pilot 2 erhält die Empfangsadresse; Start und Stopp dort erkennt der Server."""

    clock = Clock()
    service = DroneService(setup.incidents, clock)
    team = session(setup.auth, "b-team")
    service.register_controller(team, RC)
    assert service.pilot_live(team, RC)["url"] is None  # noch keine Drohne

    video, sent = linked(setup, service)
    answer = service.pilot_live(team, RC)
    assert answer["drone"] == "Florian 1" and answer["message"] == ""
    assert answer["url"].startswith("rtmp://beispiel.de:1935/v1?token=")
    assert video.publish_token in answer["url"]
    with pytest.raises(IncidentAccessError):
        service.pilot_live(session(setup.auth, "a-admin"), RC)
    with pytest.raises(LookupError):
        service.pilot_live(team, DRONE)
    video.enabled = False
    assert service.pilot_live(team, RC)["url"] is None
    video.enabled = True

    incident = create(setup, alarm_at=None)
    service.set_live(team, DRONE, autostart=True)
    ready = {"value": False}
    service.media_ready = lambda path: ready["value"]
    def later(seconds: int) -> list:
        """OSD alle 10 s, wie von einer fliegenden Drohne."""
        commands = []
        for _ in range(seconds // 10):
            clock.tick(seconds=10)
            commands += [item for item in osd(service) if item[0].endswith("/services")]
        return commands

    # Autostart, Pilot 2 meldet Erfolg, das Bild läuft.
    started = [json.loads(payload) for topic, payload in osd(service) if topic.endswith("/services")]
    reply(service, started[0])
    ready["value"] = True
    later(40)
    assert service.devices(team)[0]["live"]["status"] == "live"

    # In Pilot 2 beendet: erkannt, und der Autostart startet nicht erneut.
    ready["value"] = False
    assert not later(20)
    assert service.devices(team)[0]["live"]["status"] == "stopped"
    assert not later(120)

    # In Pilot 2 wieder gestartet.
    ready["value"] = True
    assert not later(20)
    assert service.devices(team)[0]["live"]["status"] == "live"
    texts = [entry["text"] for entry in setup.incidents.log(incident["id"])]
    assert any("an der Fernsteuerung beendet" in text for text in texts)
    assert any("an der Fernsteuerung gestartet" in text for text in texts)
    assert not any(video.publish_token in text for text in texts)


def test_live_link_and_controller_account_rules(setup) -> None:  # noqa: F811
    service = DroneService(setup.incidents)
    with pytest.raises(IncidentError, match="derselben Wehr"):
        linked(setup, service, source_org="a")
    with pytest.raises(IncidentError, match="zuerst ein Livebild"):
        service.set_live(session(setup.auth, "b-team"), DRONE, autostart=True)

    team = session(setup.auth, "b-team")
    service.register_controller(team, "RC0000001")
    assert service.device("RC0000001")["organization_id"] == setup.ids["b"]
    with pytest.raises(IncidentAccessError):
        service.register_controller(session(setup.auth, "a-admin"), "RC0000001")
    service.update_device(session(setup.auth, "kreis"), "RC0000001", blocked=True)
    with pytest.raises(IncidentAccessError):
        service.register_controller(team, "RC0000001")


def test_api_gives_each_controller_its_own_account(api, monkeypatch) -> None:  # noqa: F811
    from open_bos_stream.api import dji as dji_api
    from open_bos_stream.dji.config import DjiConfig

    monkeypatch.setattr(container.dji, "load_config", lambda: DjiConfig(
        app_id="1", app_key="k", license="l", device_accounts=True))
    created: list = []
    monkeypatch.setattr(dji_api.accounts, "create", lambda serial: created.append(serial) or "geheim")
    api.login("b-team")
    config = api.get("/api/dji/pilot-config").json()
    mqtt = config["mqtt"]
    assert mqtt["per_device"] and "password" not in mqtt
    # Kein persönlicher Name auf dem geteilten Gerät, sondern die Wehr.
    assert config["workspace_name"] == "Open BOS Drohnen"
    answer = api.post("/api/dji/pilot-account", json={"serial": "5YSZ0000000001"})
    assert answer.json() == {"username": "5YSZ0000000001", "password": "geheim", "unit_name": "Ortsfeuerwehr B"}
    for bad in ("openbos", "../etc", "kurz"):
        assert api.post("/api/dji/pilot-account", json={"serial": bad}).status_code == 422
    assert created == ["5YSZ0000000001"]
    api.login("b-zuschauer")
    assert api.post("/api/dji/pilot-account", json={"serial": "5YSZ0000000001"}).status_code == 403


def test_incident_map_lists_live_streams(api, monkeypatch) -> None:  # noqa: F811
    incident_id = api.login("b-team") or api.post("/api/incidents", json={
        "lead_organization_id": api.ids["b"], "keyword": "Suche",
    }).json()["incident"]["id"]
    assert api.get(f"/api/incidents/{incident_id}/positions").json()["streams"] == []
    from tests.test_organizations import source

    video = source("b1", api.ids["b"])
    monkeypatch.setattr(container.config, "sources", [video])
    container.dji.drones().incidents.add_source(
        {"username": "t", "role": "admin", "platform_admin": True}, incident_id, video)
    assert api.get(f"/api/incidents/{incident_id}/positions").json()["streams"] == [
        {"source_id": "b1", "name": video.name, "viewer_path": video.viewer_path},
    ]


def test_live_is_set_up_directly_on_the_drone(api, monkeypatch, tmp_path) -> None:  # noqa: F811
    saved: list = []

    class Apply:
        def update_source(self, source_id, source) -> None:
            others = [item for item in container.config.sources if item.id != source_id]
            monkeypatch.setattr(container.config, "sources", others + ([source] if source else []))
            saved.append((source_id, source))

    monkeypatch.setattr(container.config, "sources", [])
    monkeypatch.setattr(container.dji, "config_apply", Apply())
    api.login("kreis")
    service = container.dji.drones()
    topology(service)
    api.patch(f"/api/dji/devices/{DRONE}", json={"name": "Florian 1", "organization_id": api.ids["b"]})
    url = f"/api/dji/devices/{DRONE}/live"

    assert api.put(url, json={"autostart": True}).status_code == 422
    drone = next(item for item in api.put(url, json={"enabled": True}).json()["devices"]
                 if item["serial"] == DRONE)
    assert drone["receiver"] == {"enabled": True, "profile": "direct", "record": True, "quality": 0}
    source = container.config.sources[0]
    assert source.dji_serial == DRONE and source.name == "Florian 1" and source.publish_token
    assert source.organization_id == api.ids["b"]
    assert source.publish_token not in api.get("/api/dji/devices").text
    assert api.get("/api/drones/sources").json()["sources"] == []

    api.put(url, json={"record": False, "autostart": True})
    assert container.config.sources[0].incident_recording is False
    api.patch(f"/api/dji/devices/{DRONE}", json={"name": "Florian 2"})
    assert container.config.sources[0].name == "Florian 2"
    drone = next(item for item in api.put(url, json={"enabled": False}).json()["devices"]
                 if item["serial"] == DRONE)
    assert drone["receiver"]["enabled"] is False and drone["autostart"] is False
    assert container.config.sources[0].id == source.id  # Aufnahmen bleiben zugeordnet

    api.login("b-team")
    assert api.put(url, json={"enabled": True}).status_code == 403
    api.login("kreis")
    api.delete(f"/api/dji/devices/{DRONE}")
    assert container.config.sources == []


def test_existing_link_is_adopted(setup, monkeypatch) -> None:  # noqa: F811
    from open_bos_stream.dji.receiver import Receivers

    service = DroneService(setup.incidents)
    video, _ = linked(setup, service)
    stored = {"sources": [video]}

    class Apply:
        def update_source(self, source_id, source) -> None:
            stored["sources"] = [source]

    class Config:
        @property
        def sources(self):
            return stored["sources"]

    monkeypatch.setattr(container.dji, "drones", lambda: service)
    monkeypatch.setattr(container.dji, "receivers", lambda: Receivers(Apply(), Config()))
    container.dji.adopt_linked_sources()
    adopted = stored["sources"][0]
    assert adopted.id == "v1" and adopted.dji_serial == DRONE
    assert adopted.name == video.name and adopted.publish_token == video.publish_token


def test_editor_save_keeps_managed_receivers() -> None:
    from open_bos_stream.dji.receiver import keep_receivers, receiver_id
    from tests.test_organizations import source

    own = source("a1", 1)
    managed = source("dji-x", 1).model_copy(update={"dji_serial": "UAV1"})
    forged = source("neu", 1).model_copy(update={"dji_serial": "UAV2"})
    stored, submitted, kept = keep_receivers([own, managed], [own, forged])
    assert (stored, submitted, kept) == ([own], [own], [managed])
    assert receiver_id("1581F5FJC244S00ENC6T") == "dji-44s00enc6t"


def test_lens_and_quality(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    _, sent = linked(setup, service)
    team = session(setup.auth, "b-team")
    osd(service)
    assert service.devices(team)[0]["lenses"] == ["wide", "zoom", "ir"]

    service.set_quality(team, DRONE, 1)  # ohne laufendes Livebild nur gemerkt
    assert sent == []
    service.start_live(team, DRONE)
    assert sent[-1][1]["data"]["video_quality"] == 1
    reply(service, sent[-1][1])

    service.set_quality(team, DRONE, 3)
    assert sent[-1][1]["method"] == "live_set_quality" and sent[-1][1]["data"]["video_quality"] == 3
    reply(service, sent[-1][1], result=7)
    state = service.devices(team)[0]["live"]
    assert state["status"] == "live" and "Fehler 7" in state["message"]

    with pytest.raises(IncidentError):
        service.set_quality(team, DRONE, 9)

    # Ohne Antwort meldet die Seite das nach ANSWER_SECONDS.
    service.set_quality(team, DRONE, 2)
    assert service.devices(team)[0]["live"]["message"] == ""
    clock.tick(seconds=20)
    assert "Keine Antwort" in service.devices(team)[0]["live"]["message"]

    service.live.note_capacity(RC, {"live_capacity": {"device_list": [{"sn": DRONE, "camera_list": [
        {"camera_index": "67-0-0", "video_list": [
            {"video_index": "normal-0", "switchable_video_types": ["wide", "ir"]}]}]}]}})
    assert service.devices(team)[0]["lenses"] == ["wide", "ir"]


def session_of_kreis(service) -> dict:
    return {"username": "kreis", "role": "admin", "server_admin": True, "org_view": [], "org_admin": []}


def test_flight_track_without_incident(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    for lat in (53.5, 53.5, 53.6):  # Stillstand zählt nur einmal.
        clock.tick(seconds=1)
        osd(service, latitude=lat)
    first = service.flight(DRONE)
    assert first["track"] == [[9.5, 53.5], [9.5, 53.6]]
    assert service.flight(DRONE, first["last"])["track"] == []

    clock.tick(minutes=2)  # kurzes Funkloch: gleicher Flug
    osd(service, latitude=53.7)
    again = service.flight(DRONE, first["last"])
    assert again["flight"] == first["flight"] and again["track"] == [[9.5, 53.7]]

    clock.tick(minutes=6)
    osd(service, latitude=53.8)
    new = service.flight(DRONE, again["last"])
    assert new["flight"] != first["flight"] and new["track"] == [[9.5, 53.8]]

    claim(setup, service)  # Umbenennen in derselben Wehr behält die Spur
    assert service.flight(DRONE)["track"]

    claim(setup, service, "a")  # neue Wehr sieht die alte Spur nicht
    assert service.flight(DRONE)["track"] == []


def test_flight_track_stays_small(setup) -> None:  # noqa: F811
    from open_bos_stream.dji.service import TRACK_LIMIT

    service = DroneService(setup.incidents)
    for step in range(TRACK_LIMIT * 3):
        service._trace(DRONE, {"longitude": 9.0, "latitude": 53 + step / 1e6}, utc_now())
    track = service.flight(DRONE)["track"]
    assert len(track) <= TRACK_LIMIT and track[-1][1] == 53 + (TRACK_LIMIT * 3 - 1) / 1e6


def test_restart_notes_interrupted_recording_in_incident(setup) -> None:  # noqa: F811
    """Beim Beenden erklärt das Protokoll, warum es zwei Aufnahmedateien gibt."""

    from open_bos_stream.core.background import note_interrupted_recordings

    service = DroneService(setup.incidents, Clock())
    video, _ = linked(setup, service)
    incident = create(setup, alarm_at=None)
    osd(service)  # Drohne kommt in den laufenden Einsatz
    assert setup.incidents.running_ids_with_source(video.id) == [incident["id"]]

    class Recordings:
        @staticmethod
        def active_recordings():
            return [(video.id, True), ("andere", False)]

    note_interrupted_recordings(Recordings(), setup.incidents, [video])
    texts = [entry["text"] for entry in setup.incidents.log(incident["id"])]
    assert any("durch Neustart des Servers unterbrochen" in text and video.name in text for text in texts)
    assert not any("andere" in text for text in texts)
