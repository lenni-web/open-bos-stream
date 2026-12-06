"""Quadranten auf der Karte von DJI Pilot 2: Token, Ebenen, WebSocket."""

from __future__ import annotations

import json
import logging

import pytest
from starlette.websockets import WebSocketDisconnect

from open_bos_stream.core import container
from open_bos_stream.api import pilot as pilot_api
from open_bos_stream.dji.config import DjiConfig
from open_bos_stream.dji.mapsync import SHARED_GROUP_ID, changes, group_id
from tests.test_incidents import api  # noqa: F401
from tests.test_organizations import auth  # noqa: F401


RC = "5YSZ0000000001"
CONFIG = DjiConfig(app_id="1", app_key="k", license="l", device_accounts=True)
SQUARE = {"type": "Polygon", "coordinates": [[[9.0, 53.0], [9.01, 53.0], [9.01, 53.01], [9.0, 53.0]]]}
BASE = f"/map/api/v1/workspaces/{CONFIG.workspace()}"
DRAWN = {"id": "11111111-2222-3333-4444-555555555555", "name": "Marke 1",
         "resource": {"type": 0, "content": {
             "type": "Feature", "properties": {"color": "#2D8CF0"},
             "geometry": {"type": "Point", "coordinates": [9.0, 53.0]}}}}


@pytest.fixture
def pilot(api, monkeypatch):  # noqa: F811
    # DJI-Router und Pilot-Karte lesen config/dji.yaml über die DJI-Laufzeit.
    monkeypatch.setattr(container.dji, "load_config", lambda: CONFIG)
    monkeypatch.setattr(pilot_api, "PUSH_SECONDS", 0.05)
    return api


def token(client, user: str = "b-team", serial: str = RC) -> str:
    client.login(user)
    answer = client.post("/api/dji/pilot-token", json={"serial": serial})
    assert answer.status_code == 200, answer.text
    client.cookies.clear()  # Pilot 2 sendet nur den Token.
    return answer.json()["token"]


def incident(client, **extra) -> dict:
    client.login("b-team")
    values = {"lead_organization_id": client.ids["b"], "keyword": "Suche",
              "latitude": 53.0, "longitude": 9.0} | extra
    created = client.post("/api/incidents", json=values).json()["incident"]
    client.post(f"/api/incidents/{created['id']}/map/items", json={"name": "B2", "geometry": SQUARE})
    return created


def groups(client, key: str, **params) -> dict:
    answer = client.get(f"{BASE}/element-groups", headers={"x-auth-token": key}, params=params)
    assert answer.status_code == 200 and answer.json()["code"] == 0, answer.text
    return {item["id"]: item for item in answer.json()["data"]}


def names(group: dict) -> list[str]:
    return sorted(element["name"] for element in group["elements"])


def test_running_incident_is_a_locked_layer(pilot) -> None:
    created = incident(pilot)
    exercise = incident(pilot, exercise=True)
    result = groups(pilot, token(pilot))

    assert result[SHARED_GROUP_ID]["type"] == 2 and not result[SHARED_GROUP_ID]["is_lock"]
    layer = result[group_id(created["id"])]
    assert layer["type"] == 0 and layer["is_lock"] and created["code"] in layer["name"]
    assert names(layer) == ["B2 · offen", "Einsatzort"]
    square = next(item for item in layer["elements"] if item["resource"]["type"] == 2)
    assert square["resource"]["content"]["properties"]["color"] == "#2D8CF0"
    assert square["resource"]["content"]["geometry"] == SQUARE
    assert result[group_id(exercise["id"])]["name"].startswith("ÜBUNG")
    assert list(groups(pilot, token(pilot), group_id=layer["id"])) == [layer["id"]]


def test_only_own_running_incidents(pilot) -> None:
    created = incident(pilot)
    other = token(pilot, "a-admin", "5YSZ0000000009")
    assert list(groups(pilot, other)) == [SHARED_GROUP_ID]

    key = token(pilot)
    pilot.login("b-team")
    pilot.post(f"/api/incidents/{created['id']}/status", json={"status": "ended"})
    pilot.cookies.clear()
    assert list(groups(pilot, key)) == [SHARED_GROUP_ID]


def test_token_is_required_and_only_valid_here(pilot) -> None:
    key = token(pilot)
    url = f"{BASE}/element-groups"
    assert pilot.get(url).status_code == 401
    assert pilot.get(url, headers={"x-auth-token": "falsch"}).status_code == 401
    # Kein Ersatz für die Browser-Sitzung und umgekehrt.
    assert pilot.get("/api/incidents", headers={"cookie": f"open_bos_session={key}"}).status_code == 401
    pilot.login("b-team")
    session = next(iter(pilot.cookies.values()))
    pilot.cookies.clear()
    assert pilot.get(url, headers={"x-auth-token": session}).status_code == 401
    wrong = "/map/api/v1/workspaces/anderer/element-groups"
    assert pilot.get(wrong, headers={"x-auth-token": key}).status_code == 404


def test_blocked_controller_loses_access(pilot) -> None:
    key = token(pilot)
    pilot.login("kreis")
    assert pilot.patch(f"/api/dji/devices/{RC}", json={"blocked": True}).status_code == 200
    pilot.cookies.clear()
    assert pilot.get(f"{BASE}/element-groups", headers={"x-auth-token": key}).status_code == 401


def test_token_names_the_wehr_not_the_person(pilot) -> None:
    pilot.login("b-team")
    answer = pilot.post("/api/dji/pilot-token", json={"serial": RC})
    assert answer.json()["user_name"] == "Ortsfeuerwehr B"  # ohne Kurznamen
    pilot.login("a-admin")
    answer = pilot.post("/api/dji/pilot-token", json={"serial": "5YSZ0000000009"})
    assert answer.json()["user_name"] == "OF A"


def test_viewer_gets_no_token(pilot) -> None:
    pilot.login("b-zuschauer")
    assert pilot.post("/api/dji/pilot-token", json={"serial": RC}).status_code == 403


def test_drawn_elements_are_kept_for_the_own_wehr(pilot) -> None:
    key = token(pilot)
    created = incident(pilot)
    pilot.cookies.clear()
    headers = {"x-auth-token": key}
    shared = f"{BASE}/element-groups/{SHARED_GROUP_ID}/elements"

    assert pilot.post(shared, json=DRAWN, headers=headers).json()["data"] == {"id": DRAWN["id"]}
    assert pilot.post(shared, json=DRAWN, headers=headers).status_code == 200  # Wiederholung
    locked = f"{BASE}/element-groups/{group_id(created['id'])}/elements"
    assert pilot.post(locked, json=DRAWN, headers=headers).status_code == 422

    other = token(pilot, "a-admin", "5YSZ0000000009")
    assert groups(pilot, other)[SHARED_GROUP_ID]["elements"] == []
    element = f"{BASE}/elements/{DRAWN['id']}"
    assert pilot.delete(element, headers={"x-auth-token": other}).status_code == 404
    assert pilot.post(shared, json=DRAWN, headers={"x-auth-token": other}).status_code == 404

    # Einsatzkarte: Zeichnungen der eigenen Wehr, für andere nicht.
    pilot.login("b-zuschauer")
    drawn = pilot.get("/api/pilot-elements").json()["features"]
    assert [(item["properties"]["name"], item["properties"]["color"]) for item in drawn] == [("Marke 1", "#2D8CF0")]
    assert drawn[0]["geometry"] == DRAWN["resource"]["content"]["geometry"]
    # Angezeigt wird die Wehr der Fernsteuerung, nicht die Person.
    assert drawn[0]["properties"]["user_name"] == "Ortsfeuerwehr B"
    assert groups(pilot, key)[SHARED_GROUP_ID]["elements"][0]["resource"]["user_name"] == "Ortsfeuerwehr B"
    pilot.login("a-admin")
    assert pilot.get("/api/pilot-elements").json()["features"] == []
    pilot.cookies.clear()

    assert pilot.put(element, json={"name": "Neu"}, headers=headers).status_code == 200
    assert names(groups(pilot, key)[SHARED_GROUP_ID]) == ["Neu"]
    assert pilot.delete(element, headers=headers).status_code == 200
    assert groups(pilot, key)[SHARED_GROUP_ID]["elements"] == []


def test_invalid_elements_are_rejected(pilot) -> None:
    headers = {"x-auth-token": token(pilot)}
    shared = f"{BASE}/element-groups/{SHARED_GROUP_ID}/elements"
    for bad in (
        DRAWN | {"id": "../x"},
        DRAWN | {"resource": {"type": 7, "content": {}}},
        DRAWN | {"resource": {"type": 0, "content": {"geometry": {"x": "y" * 30_000}}}},
    ):
        assert pilot.post(shared, json=bad, headers=headers).status_code == 422


def test_socket_reports_changes(pilot) -> None:
    key = token(pilot)
    created = incident(pilot)
    layer = group_id(created["id"])
    with pilot.websocket_connect(f"/pilot/ws?x-auth-token={key}") as socket:
        first = socket.receive_json()
        assert first["biz_code"] == "map_group_refresh"
        assert set(first["data"]["ids"]) == {SHARED_GROUP_ID, layer}

        pilot.login("b-team")
        item = pilot.get(f"/api/incidents/{created['id']}/map").json()["items"][0]
        url = f"/api/incidents/{created['id']}/map/items/{item['id']}"
        pilot.patch(url, json={"status": "searching"})
        update = socket.receive_json()
        assert update["biz_code"] == "map_element_update"
        assert update["data"]["group_id"] == layer
        assert update["data"]["name"] == "B2 · wird abgesucht"

        pilot.delete(url)
        assert socket.receive_json()["biz_code"] == "map_element_delete"

        pilot.post(f"/api/incidents/{created['id']}/status", json={"status": "ended"})
        assert socket.receive_json()["biz_code"] == "map_element_delete"  # Einsatzort
        assert socket.receive_json()["data"] == {"ids": [layer]}


def test_socket_needs_a_token(pilot) -> None:
    with pytest.raises(WebSocketDisconnect):
        with pilot.websocket_connect("/pilot/ws?x-auth-token=falsch"):
            pass


def element(name: str, serial: str | None = None) -> dict:
    return {"id": name, "name": name, "resource": {}, "serial": serial}


def test_changes_skip_own_elements_and_bundle_many() -> None:
    old = {"g": {"name": "G", "elements": {}}}
    own = {"g": {"name": "G", "elements": {"a": element("a", RC)}}}
    assert changes(old, own, RC, 1) == []
    assert changes(old, own, "andere", 1)[0]["biz_code"] == "map_element_create"
    many = {"g": {"name": "G", "elements": {str(i): element(str(i)) for i in range(30)}}}
    assert [item["biz_code"] for item in changes(old, many, RC, 1)] == ["map_group_refresh"]


def test_token_is_not_logged() -> None:
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, "", 0, '%s - "WebSocket %s" [accepted]',
        ("10.0.0.1:1", "/pilot/ws?x-auth-token=abc.def"), None)
    pilot_api._HideToken().filter(record)
    assert "abc.def" not in record.getMessage() and "x-auth-token=***" in record.getMessage()


TOPOLOGY = f"/manage/api/v1/workspaces/{CONFIG.workspace()}/devices/topologies"
OTHER_RC, DRONE = "5YSZ0000000002", "1581F000000001"


def send(serial: str, channel: str, data: dict, **extra) -> None:
    root = "sys" if channel == "status" else "thing"
    container.dji.drones().handle(
        f"{root}/product/{serial}/{channel}", json.dumps({"data": data, **extra}))


def flying(client) -> dict:
    """Laufender Einsatz mit sendender Drohne an einer zweiten Fernsteuerung."""

    created = incident(client)
    send(OTHER_RC, "status", {"type": 144, "sub_type": 0, "sub_devices": [
        {"sn": DRONE, "type": 77, "sub_type": 1}]}, method="update_topo")
    send(OTHER_RC, "osd", {"latitude": 53.02, "longitude": 9.02})
    send(DRONE, "osd", {"latitude": 53.01, "longitude": 9.01, "elevation": 40,
                        "attitude_head": 90}, gateway=OTHER_RC)
    client.login("kreis")
    answer = client.patch(f"/api/dji/devices/{DRONE}", json={"organization_id": client.ids["b"]})
    assert answer.status_code == 200, answer.text
    client.login("b-team")
    answer = client.post(f"/api/incidents/{created['id']}/drones/{DRONE}")
    assert answer.status_code in (200, 201), answer.text
    return created


def participants(client, key: str) -> dict:
    answer = client.get(TOPOLOGY, headers={"x-auth-token": key})
    assert answer.status_code == 200 and answer.json()["code"] == 0, answer.text
    return {
        device["sn"]: (role, device)
        for group in answer.json()["data"]["list"]
        for role in ("hosts", "parents")
        for device in group[role]
    }


def share(client, incident_id: int) -> None:
    client.login("b-team")
    answer = client.put(f"/api/incidents/{incident_id}/location",
                         json={"latitude": 53.03, "longitude": 9.03})
    assert answer.status_code == 200, answer.text
    client.cookies.clear()


def test_other_drones_and_shared_locations(pilot) -> None:
    created = flying(pilot)
    share(pilot, created["id"])
    result = participants(pilot, token(pilot))

    role, drone = result.pop(DRONE)
    assert role == "hosts" and drone["device_model"]["key"] == "0-77-1"
    assert result.pop(OTHER_RC)[0] == "parents"
    ((serial, (role, person)),) = result.items()
    assert role == "parents" and "b-team" not in serial
    assert person["icon_urls"]["normal_icon_url"].endswith("tsa_person_normal")

    # Die eigene Fernsteuerung samt Drohne zeigt Pilot 2 selbst.
    assert list(participants(pilot, token(pilot, serial=OTHER_RC))) == [serial]
    # Unbeteiligte Wehren sehen nichts davon.
    assert participants(pilot, token(pilot, "a-admin", "5YSZ0000000009")) == {}
    assert pilot.get(TOPOLOGY).status_code == 401


def test_socket_sends_positions(pilot) -> None:
    key = token(pilot)
    created = flying(pilot)
    pilot.cookies.clear()
    with pilot.websocket_connect(f"/pilot/ws?x-auth-token={key}") as socket:
        assert socket.receive_json()["biz_code"] == "map_group_refresh"
        assert socket.receive_json()["biz_code"] == "device_update_topo"
        first = {item["data"]["sn"]: item for item in (socket.receive_json(), socket.receive_json())}
        assert {item["biz_code"] for item in first.values()} == {"device_osd"}
        host = first[DRONE]["data"]["host"]
        assert (host["latitude"], host["elevation"], host["attitude_head"]) == (53.01, 40, 90)

        pilot.login("b-team")
        pilot.post(f"/api/incidents/{created['id']}/status", json={"status": "ended"})
        for _ in range(100):
            if socket.receive_json()["biz_code"] == "device_update_topo":
                break
        else:
            pytest.fail("Liste wurde nach Einsatzende nicht erneuert.")
    assert participants(pilot, key) == {}


def test_shared_location_shows_its_age(pilot) -> None:
    created = incident(pilot)
    url = f"/api/incidents/{created['id']}/location"
    pilot.login("b-team")
    body = {"latitude": 53.03, "longitude": 9.03, "age": 250}
    assert pilot.put(url, json=body).status_code == 200
    person = pilot.get(f"/api/incidents/{created['id']}/positions").json()["persons"][0]
    assert 250 <= person["age"] < 260 and "measured" not in person

    ((_, device),) = participants(pilot, token(pilot)).values()
    assert device["device_callsign"].endswith("Stand vor 4 min")


def test_open_polygon_ring_is_closed_for_the_incident_map() -> None:
    from open_bos_stream.dji.mapsync import _closed

    ring = [[9.0, 53.0], [9.01, 53.0], [9.01, 53.01]]
    closed = _closed({"type": "Polygon", "coordinates": [ring]})
    assert closed["coordinates"][0] == [*ring, ring[0]]
    assert _closed(closed) == closed
    point = {"type": "Point", "coordinates": [9.0, 53.0]}
    assert _closed(point) == point


def test_pilot_area_becomes_a_quadrant(pilot) -> None:
    key = token(pilot)
    created = incident(pilot)
    headers = {"x-auth-token": key}
    shared = f"{BASE}/element-groups/{SHARED_GROUP_ID}/elements"
    open_ring = [[9.02, 53.0], [9.03, 53.0], [9.03, 53.01]]  # Pilot 2 lässt den Endpunkt weg
    area = {"id": "22222222-2222-3333-4444-555555555555", "name": "B2", "resource": {"type": 2, "content": {
        "type": "Feature", "properties": {"color": "#FFBB00"},
        "geometry": {"type": "Polygon", "coordinates": [open_ring]}}}}
    pilot.cookies.clear()
    assert pilot.post(shared, json=area, headers=headers).status_code == 200
    assert pilot.post(shared, json=DRAWN, headers=headers).status_code == 200
    url = f"/api/incidents/{created['id']}/map/items/from-pilot/"

    pilot.login("a-admin")  # andere Wehr: sieht die Zeichnung nicht
    assert pilot.post(url + area["id"]).status_code == 404
    pilot.login("b-zuschauer")  # sieht sie, darf den Einsatz aber nicht bearbeiten
    assert pilot.post(url + area["id"]).status_code == 403
    pilot.login("b-team")
    assert pilot.post(url + DRAWN["id"]).status_code == 422  # Punkt, keine Fläche
    answer = pilot.post(url + area["id"])
    assert answer.status_code == 200, answer.text
    item = next(item for item in answer.json()["items"] if item["name"] == "B2 2")  # B2 gibt es schon
    assert item["status"] == "open" and item["geometry"]["coordinates"][0] == [*open_ring, open_ring[0]]
    assert [feature["id"] for feature in pilot.get("/api/pilot-elements").json()["features"]] == [DRAWN["id"]]
    assert pilot.post(url + area["id"]).status_code == 404  # schon übernommen


def drawing(element_id: str, name: str, longitude: float) -> dict:
    return {"id": element_id, "name": name, "resource": {"type": 2, "content": {
        "type": "Feature", "properties": {"color": "#2D8CF0"},
        "geometry": {"type": "Polygon", "coordinates": [
            [[longitude, 53.0], [longitude + 0.001, 53.0], [longitude + 0.001, 53.001]]]}}}}


def test_incident_end_removes_its_drawings(pilot) -> None:
    from sqlalchemy import update as sql_update

    from open_bos_stream.db.schema import pilot_elements

    key = token(pilot)
    headers = {"x-auth-token": key}
    shared = f"{BASE}/element-groups/{SHARED_GROUP_ID}/elements"
    pilot.cookies.clear()
    old = drawing("33333333-0000-0000-0000-000000000001", "Alt", 9.001)
    assert pilot.post(shared, json=old, headers=headers).status_code == 200
    # Vor Einsatzbeginn gezeichnet: gehört nicht zum Einsatz.
    with container.incident_service.org.db.engine.begin() as connection:
        connection.execute(sql_update(pilot_elements).values(created_ms=1000))

    created = incident(pilot)
    other = incident(pilot, latitude=53.0, longitude=9.5)  # läuft weiter, ~33 km entfernt
    pilot.cookies.clear()
    near = drawing("33333333-0000-0000-0000-000000000002", "Fläche Nord", 9.002)
    far = drawing("33333333-0000-0000-0000-000000000003", "Weit weg", 9.501)
    for item in (near, far):
        assert pilot.post(shared, json=item, headers=headers).status_code == 200

    with pilot.websocket_connect(f"/pilot/ws?x-auth-token={key}") as socket:
        socket.receive_json()  # erstes Neuladen aller Ebenen
        pilot.login("b-team")
        pilot.post(f"/api/incidents/{created['id']}/status", json={"status": "ended"})
        # Die zeichnende Fernsteuerung lädt die geteilte Ebene neu.
        refreshed: set[str] = set()
        for _ in range(10):
            message = socket.receive_json()
            if message["biz_code"] == "map_group_refresh":
                refreshed |= set(message["data"]["ids"])
            if SHARED_GROUP_ID in refreshed:
                break
        assert refreshed == {SHARED_GROUP_ID, group_id(created["id"])}

    remaining = {feature["id"] for feature in pilot.get("/api/pilot-elements").json()["features"]}
    assert remaining == {old["id"], far["id"]}
    log = pilot.get(f"/api/incidents/{created['id']}").json()
    assert "Fläche Nord" in json.dumps(log, ensure_ascii=False)
    # Quadranten des Einsatzes bleiben.
    assert [item["name"] for item in pilot.get(f"/api/incidents/{created['id']}/map").json()["items"]] == ["B2"]

    # Ende des zweiten Einsatzes: seine Zeichnung geht, die alte bleibt.
    pilot.post(f"/api/incidents/{other['id']}/status", json={"status": "ended"})
    assert {feature["id"] for feature in pilot.get("/api/pilot-elements").json()["features"]} == {old["id"]}


def test_changes_reload_when_own_element_is_gone() -> None:
    before = {"g": {"name": "G", "elements": {"a": element("a", RC)}}}
    after = {"g": {"name": "G", "elements": {}}}
    assert changes(before, after, RC, 1) == [
        {"biz_code": "map_group_refresh", "version": "1.0", "timestamp": 1, "data": {"ids": ["g"]}}]
