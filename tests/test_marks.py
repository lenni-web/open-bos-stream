"""Funde, taktische Zeichen und überflogene Fläche auf der Einsatzkarte."""

from __future__ import annotations

import json

import pytest

from open_bos_stream.core import container
from open_bos_stream.dji import coverage
from open_bos_stream.dji.mapsync import SHARED_GROUP_ID, group_id
from open_bos_stream.dji.service import DroneService
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.marks import TACTICAL_SIGNS, IncidentMarks
from open_bos_stream.incidents.service import IncidentAccessError, IncidentError
from tests.test_dji import Clock, claim, osd, topology
from tests.test_incidents import api, create, setup  # noqa: F401
from tests.test_organizations import auth, session  # noqa: F401
from tests.test_pilot_map import BASE, DRAWN, SQUARE, groups, incident, pilot, token  # noqa: F401


def test_findings_and_signs_in_the_incident(setup) -> None:  # noqa: F811
    team = session(setup.auth, "b-team")
    created = create(setup, alarm_at=None)
    marks = IncidentMarks(setup.incidents)
    before = IncidentMap(setup.incidents).revision(created["id"])

    finding = marks.add(team, created["id"], kind="finding", latitude=53.1, longitude=9.2,
                        label="Rucksack", note="am Wegrand")
    sign = marks.add(team, created["id"], kind="sign", symbol="einsatzleitung", latitude=53.0, longitude=9.0)
    assert finding["title"] == "Fund Rucksack" and finding["origin_label"] == "Karte"
    assert sign["title"] == "Einsatzleitung" and sign["symbol"] == "einsatzleitung"
    assert IncidentMap(setup.incidents).revision(created["id"]) == before + 2
    state = IncidentMap(setup.incidents).state(created)
    assert [item["title"] for item in state["marks"]] == ["Fund Rucksack", "Einsatzleitung"]
    assert state["signs"] == TACTICAL_SIGNS
    texts = [entry["text"] for entry in setup.incidents.log(created["id"])]
    assert any("Fund Rucksack markiert (Karte, 53.10000, 9.20000): am Wegrand" in text for text in texts)
    assert any("Taktisches Zeichen gesetzt: Einsatzleitung" in text for text in texts)

    moved = marks.update(team, created["id"], finding["id"], label="Rucksack rot", latitude=53.2, longitude=9.2)
    assert moved["label"] == "Rucksack rot" and moved["latitude"] == 53.2
    marks.delete(team, created["id"], sign["id"])
    assert [item["id"] for item in marks.items(created["id"])] == [finding["id"]]

    with pytest.raises(IncidentError):
        marks.add(team, created["id"], kind="sign", symbol="erfunden", latitude=53.0, longitude=9.0)
    with pytest.raises(IncidentError):
        marks.add(team, created["id"], kind="finding", latitude=91, longitude=9.0)
    with pytest.raises(IncidentError):
        marks.add(team, created["id"], kind="finding", latitude=53, longitude=9, snapshot="../x.jpg")
    with pytest.raises(LookupError):  # fremde Wehr sieht den Einsatz nicht
        marks.add(session(setup.auth, "a-admin"), created["id"], kind="finding", latitude=53, longitude=9)
    with pytest.raises(IncidentAccessError):
        marks.add(session(setup.auth, "b-zuschauer"), created["id"], kind="finding", latitude=53, longitude=9)

    setup.incidents.set_status(team, created["id"], "ended")
    with pytest.raises(IncidentError):
        marks.add(team, created["id"], kind="finding", latitude=53, longitude=9)


def test_api_finding_is_pushed(api, monkeypatch) -> None:  # noqa: F811
    sent = []
    monkeypatch.setattr(container.push_service, "enqueue", lambda notice: sent.append(notice) or True)
    api.login("b-team")
    created = api.post("/api/incidents", json={"lead_organization_id": api.ids["b"], "keyword": "Suche"}).json()
    incident_id = created["incident"]["id"]
    answer = api.post(f"/api/incidents/{incident_id}/map/marks", json={
        "kind": "finding", "latitude": 53.0, "longitude": 9.0, "label": "Jacke", "origin": "live"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["marks"][0]["origin_label"] == "Livebild"
    finding = [notice for notice in sent if notice.event == "incident_finding"]
    assert len(finding) == 1 and "Fund Jacke" in finding[0].body and finding[0].incident_id == incident_id
    sign = api.post(f"/api/incidents/{incident_id}/map/marks", json={
        "kind": "sign", "symbol": "startplatz", "latitude": 53.0, "longitude": 9.0})
    assert sign.status_code == 200
    assert len([notice for notice in sent if notice.event == "incident_finding"]) == 1
    assert api.post(f"/api/incidents/{incident_id}/map/marks", json={
        "kind": "finding", "latitude": 53.0, "longitude": 9.0, "origin": "pilot"}).status_code == 422


def test_marks_reach_pilot_and_findings_come_back(pilot, monkeypatch) -> None:  # noqa: F811
    sent = []
    monkeypatch.setattr(container.push_service, "enqueue", lambda notice: sent.append(notice) or True)
    created = incident(pilot)
    pilot.login("b-team")
    pilot.post(f"/api/incidents/{created['id']}/map/marks", json={
        "kind": "sign", "symbol": "einsatzleitung", "latitude": 53.0, "longitude": 9.0, "label": "ELW"})
    key = token(pilot)
    layer = groups(pilot, key)[group_id(created["id"])]
    sign = next(item for item in layer["elements"] if item["name"] == "Einsatzleitung: ELW")
    assert sign["resource"]["type"] == 0
    assert sign["resource"]["content"]["geometry"]["coordinates"] == [9.0, 53.0]

    # Ein Punkt „Fund …“ aus Pilot 2 wird sofort ein Fund des Einsatzes.
    found = DRAWN | {"name": "Fund: Person am Waldrand"}
    answer = pilot.post(f"{BASE}/element-groups/{SHARED_GROUP_ID}/elements",
                        headers={"x-auth-token": key}, json=found)
    assert answer.json()["code"] == 0, answer.text
    result = groups(pilot, key)
    assert result[SHARED_GROUP_ID]["elements"] == []
    assert "Fund Person am Waldrand" in [item["name"] for item in result[group_id(created["id"])]["elements"]]
    pilot.login("b-team")
    state = pilot.get(f"/api/incidents/{created['id']}/map").json()
    mark = next(item for item in state["marks"] if item["kind"] == "finding")
    assert mark["origin"] == "pilot" and mark["created_by"].startswith("b-team (Fernsteuerung")
    assert [notice.event for notice in sent].count("incident_finding") == 1

    # Andere Punkte bleiben Zeichnungen und lassen sich übernehmen.
    pilot.post(f"{BASE}/element-groups/{SHARED_GROUP_ID}/elements", headers={"x-auth-token": key}, json=DRAWN)
    pilot.login("b-team")
    taken = pilot.post(f"/api/incidents/{created['id']}/map/marks/from-pilot/{DRAWN['id']}",
                       json={"kind": "sign", "symbol": "startplatz"})
    assert taken.status_code == 200, taken.text
    assert [item["title"] for item in taken.json()["marks"] if item["kind"] == "sign"][-1] == \
        "Start- und Landeplatz Drohne: Marke 1"


def test_swath_and_fraction() -> None:
    assert round(coverage.swath_width(50), 1) == 57.7
    # Senkrecht über einen 100 m breiten Streifen fliegen, 50 m hoch.
    points = [(index * 2, 9.0 + index * 0.0002, 53.0, 50.0, -90.0) for index in range(60)]
    strips = coverage.segments(points)
    ring = [[9.0, 52.9998], [9.01, 52.9998], [9.01, 53.0002], [9.0, 53.0002], [9.0, 52.9998]]
    assert coverage.covered_fraction(ring, strips) > 0.95
    # Schräge Kamera, Boden und Lücken zählen nicht.
    assert coverage.segments([(0, 9.0, 53.0, 50.0, -20.0), (1, 9.0001, 53.0, 50.0, -20.0)]) == []
    assert coverage.segments([(0, 9.0, 53.0, 2.0, None)]) == []
    far = coverage.segments([(0, 9.0, 53.0, 50.0, None), (100, 9.0005, 53.0, 50.0, None)])
    assert all(strip[0] == strip[2] for strip in far)
    away = [[9.1, 53.1], [9.2, 53.1], [9.2, 53.2], [9.1, 53.1]]
    assert coverage.covered_fraction(away, strips) == 0
    geojson = coverage.strips_geojson(strips)
    assert len(geojson["features"]) == 1 and geojson["features"][0]["properties"]["width_m"] == 57.7


def test_incident_coverage_per_quadrant(setup) -> None:  # noqa: F811
    clock = Clock()
    service = DroneService(setup.incidents, clock)
    topology(service)
    claim(setup, service)
    created = create(setup, alarm_at=None)
    team = session(setup.auth, "b-team")
    incident_map = IncidentMap(setup.incidents)
    incident_map.add_item(team, created["id"], name="Q1", geometry=SQUARE)
    for index in range(40):
        osd(service, latitude=53.0 + index * 0.00025, longitude=9.005, elevation=60.0,
            **{"67-0-0": {"gimbal_pitch": -90.0}})
        clock.tick(seconds=2)
    result = service.coverage(created, incident_map.items(created["id"]))
    # Streifen von etwa 69 m quer durch das Dreieck (gut 370 000 m²): etwa 10 %.
    percent = next(iter(result["items"].values()))
    assert 7 <= percent <= 13
    assert result["strips"]["features"]
    assert service.coverage_percent(created["id"]) == result["items"]
    assert json.dumps(result)  # für die Antwort serialisierbar
