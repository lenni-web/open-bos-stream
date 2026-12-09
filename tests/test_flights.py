"""Flugbuch und Akkus aus den DJI-Flugdaten."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from open_bos_stream.db.schema import flights
from open_bos_stream.dji import batteries as battery_rules
from open_bos_stream.dji.service import DroneService
from open_bos_stream.dji.telemetry import batteries, extract
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError
from tests.test_dji import DRONE, RC, Clock, claim, osd, topology
from tests.test_incidents import create, setup  # noqa: F401
from tests.test_organizations import auth, session  # noqa: F401


def pack(serial="BAT01", **values) -> dict:
    item = {"sn": serial, "capacity_percent": 80, "loop_times": 12, "temperature": 30.0,
            "voltage": 15600, "high_voltage_storage_days": 0}
    item.update(values)
    return {"capacity_percent": item["capacity_percent"], "remain_flight_time": 900, "batteries": [item]}


def fly(service, clock, seconds, *, step=5, **data):
    """``seconds`` lang in der Luft, alle ``step`` Sekunden eine Nachricht."""

    for index in range(seconds // step + 1):
        osd(service, latitude=53.5 + index * 0.0001, mode_code=3, **data)
        clock.tick(seconds=step)


def prepared(setup, clock=None):  # noqa: F811
    clock = clock or Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    service.register_controller(session(setup.auth, "b-team"), RC)
    return service, clock


def test_telemetry_reads_gimbal_and_batteries() -> None:
    data = {"67-0-0": {"gimbal_pitch": -88.5, "payload_index": "67-0-0"}, "battery": pack()}
    assert extract(data)["gimbal_pitch"] == -88.5
    assert batteries(data) == [{"serial": "BAT01", "percent": 80, "cycles": 12, "temperature": 30.0,
                                "voltage_mv": 15600, "high_voltage_days": 0}]
    assert batteries({"battery": {"batteries": [{"sn": "../x"}, "kaputt"]}}) == []


def test_flight_from_takeoff_to_landing_with_pilot(setup) -> None:  # noqa: F811
    service, clock = prepared(setup)
    osd(service, mode_code=0)  # am Boden: kein Flug
    fly(service, clock, 120, elevation=55.0, home_distance=300.0, battery=pack())
    osd(service, mode_code=0, battery=pack(capacity_percent=41))

    team = session(setup.auth, "b-team")
    log = service.flight_log(team)
    assert log["summary"]["flights"] == 1
    entry = log["flights"][0]
    assert not entry["open"]
    assert entry["pilot_user_id"] == team["user_id"] and entry["pilot_name"] == "b-team"
    assert entry["drone_name"] == "Florian 1"
    assert 120 <= entry["duration_s"] <= 130
    assert entry["max_height_m"] == 55.0 and entry["max_distance_m"] == 300.0
    assert entry["path_m"] > 100
    assert entry["battery_start"] == 80 and entry["battery_end"] == 41
    assert entry["batteries"] == ["BAT01"]
    battery = service.battery_list(team)[0]
    assert battery["flights"] == 1 and battery["flight_seconds"] == entry["duration_s"]


def test_short_hops_do_not_count_and_gaps_end_flights(setup) -> None:  # noqa: F811
    service, clock = prepared(setup)
    fly(service, clock, 5)
    osd(service, mode_code=0)
    assert service.flight_log(session(setup.auth, "kreis"))["summary"]["flights"] == 0

    fly(service, clock, 60)
    clock.tick(minutes=10)
    assert service.close_stale_flights() == 1
    fly(service, clock, 60)  # nach der Pause ein neuer Flug
    osd(service, mode_code=0)
    assert service.flight_log(session(setup.auth, "kreis"))["summary"]["flights"] == 2


def test_open_flight_is_visible_and_closed_after_restart(setup) -> None:  # noqa: F811
    service, clock = prepared(setup)
    fly(service, clock, 60)
    entry = service.flight_log(session(setup.auth, "kreis"))["flights"][0]
    assert entry["open"] and entry["duration_s"] >= 60

    restarted = DroneService(setup.incidents, clock)
    assert restarted.close_interrupted_flights() == 1
    with setup.auth.org.db.engine.connect() as connection:
        assert connection.execute(select(flights.c.open)).scalar_one() is False


def test_flight_belongs_to_incident(setup) -> None:  # noqa: F811
    service, clock = prepared(setup)
    incident = create(setup, alarm_at=None)
    fly(service, clock, 30)
    osd(service, mode_code=0)
    rows = service.incident_flights(session(setup.auth, "b-team"), incident["id"])
    assert len(rows) == 1 and rows[0]["incident_id"] == incident["id"]
    log = service.flight_log(session(setup.auth, "b-team"))
    assert log["flights"][0]["incident"]["code"] == incident["code"]


def test_rights_and_corrections(setup) -> None:  # noqa: F811
    service, clock = prepared(setup)
    fly(service, clock, 30)
    osd(service, mode_code=0)
    flight_id = service.flight_log(session(setup.auth, "kreis"))["flights"][0]["id"]

    # Andere Wehr sieht nichts, Zuschauer der Wehr sehen, ändern aber nicht.
    assert service.flight_log(session(setup.auth, "a-admin"))["flights"] == []
    viewer = session(setup.auth, "b-zuschauer")
    assert not service.flight_log(viewer)["flights"][0]["can_note"]
    with pytest.raises(IncidentAccessError):
        service.update_flight(viewer, flight_id, note="x")

    # Der Pilot trägt eine Notiz ein, ändert aber nicht den Piloten.
    team = session(setup.auth, "b-team")
    assert service.update_flight(team, flight_id, note="Übungsflug")["note"] == "Übungsflug"
    with pytest.raises(IncidentAccessError):
        service.update_flight(team, flight_id, pilot_user_id=None)

    # Admins der Wehr korrigieren den Piloten, nur auf Mitglieder der Wehr.
    admin = session(setup.auth, "kreis")
    choices = service.pilot_choices(admin, flight_id)
    assert {entry["name"] for entry in choices} == {"b-team", "b-zuschauer"}
    with pytest.raises(IncidentError):
        service.update_flight(admin, flight_id, pilot_user_id=admin["user_id"])
    changed = service.update_flight(admin, flight_id, pilot_user_id=viewer["user_id"])
    assert changed["pilot_name"] == "b-zuschauer" and changed["updated_by"] == "kreis"
    # Der frühere Pilot sieht den Flug weiter über seine Wehr.
    assert service.my_flights(team, "2000-01-01")["flights"] == 0
    assert service.my_flights(viewer, "2000-01-01")["flights"] == 1

    csv = "".join(service.flights_csv(admin))
    assert "Florian 1" in csv and "b-zuschauer" in csv and "Übungsflug" in csv


def test_battery_warnings_are_announced_once(setup) -> None:  # noqa: F811
    service, clock = prepared(setup)
    told = []
    service.notify_battery = lambda device, serial, text: told.append((device["serial"], serial, text))

    fly(service, clock, 30, battery=pack(loop_times=250, temperature=12.0))
    assert [(drone, serial) for drone, serial, _ in told] == [(DRONE, "BAT01")]
    assert "Ladezyklen" in told[0][2] and "vorwärmen" in told[0][2]
    fly(service, clock, 60, battery=pack(loop_times=250, temperature=64.0))
    osd(service, mode_code=0, battery=pack(capacity_percent=7, loop_times=250))
    assert len(told) == 3  # heiß, dann Tiefentladung bei der Landung

    admin = session(setup.auth, "kreis")
    item = service.battery_list(admin)[0]
    assert [entry["key"] for entry in item["warnings"]] == ["cycles", "hot", "cold", "deep"]
    assert item["max_temperature"] == 64.0 and item["min_temperature"] == 12.0

    with pytest.raises(IncidentAccessError):
        service.update_battery(session(setup.auth, "b-team"), "BAT01", reset=True)
    item = service.update_battery(admin, "BAT01", reset=True, note="geprüft")
    # Ereignisse sind zurückgesetzt, die Zyklen bleiben ein Hinweis.
    assert [entry["key"] for entry in item["warnings"]] == ["cycles"] and item["note"] == "geprüft"
    assert service.battery_list(session(setup.auth, "a-admin")) == []


def test_battery_rules() -> None:
    assert battery_rules.state_warnings(199, 9) == set()
    assert battery_rules.state_warnings(200, 10) == {"cycles", "storage"}
    assert battery_rules.flight_events(14.0, 30) == {"cold"}
    assert battery_rules.flight_events(14.0, 300) == set()
    assert battery_rules.landing_events(9) == {"deep"}
    assert json.dumps(battery_rules.ordered({"deep", "cycles"})) == '["cycles", "deep"]'
