"""Andere Drohnen und geteilte Standorte auf der Karte von DJI Pilot 2.

Cloud API „Situation Awareness“: Pilot 2 holt die Teilnehmerliste per HTTP und
lädt sie nach ``device_update_topo`` neu; Positionen kommen als ``device_osd``
über den WebSocket. Gezeigt wird nur, was gerade zu laufenden, für das Konto
sichtbaren Einsätzen sendet. Die anfragende Fernsteuerung und ihre Drohne
fehlen, die zeigt Pilot 2 selbst.
"""

from __future__ import annotations

import uuid

from open_bos_stream.dji.service import DroneService


# Gerätearten (domain) der Cloud API.
DOMAIN_AIRCRAFT = "0"
DOMAIN_CONTROLLER = "2"
# Für Personen kennt die Cloud API kein Modell: Sie melden sich als
# Fernsteuerung (RC Pro) mit eigenem Symbol.
PERSON_TYPE = 144
PERSON_ICONS = {
    "normal_icon_url": "resource://pilot/drawable/tsa_person_normal",
    "selected_icon_url": "resource://pilot/drawable/tsa_person_select",
}
OSD_VALUES = (
    ("height", "height"),
    ("elevation", "elevation"),
    ("heading", "attitude_head"),
    ("horizontal_speed", "horizontal_speed"),
    ("vertical_speed", "vertical_speed"),
)


def _position(values: dict) -> dict | None:
    """``host`` einer ``device_osd``-Meldung, oder None ohne Standort."""

    if "latitude" not in values or "longitude" not in values:
        return None
    return {"latitude": values["latitude"], "longitude": values["longitude"]} | {
        target: values.get(source, 0) for source, target in OSD_VALUES
    }


def _entry(serial: str, callsign: str, domain: str, model_type: int | None,
           sub_type: int | None, icons: dict | None = None) -> dict:
    key = f"{domain}-{model_type or 0}-{sub_type or 0}"
    return {
        "sn": serial,
        "device_callsign": callsign,
        # Die Doku nennt das Feld "key", der Demo-Server "device_model_key".
        "device_model": {
            "key": key, "device_model_key": key, "domain": domain,
            "type": str(model_type or 0), "sub_type": str(sub_type or 0),
        },
        "online_status": True,
        "user_id": "",
        "user_callsign": callsign,
        "icon_urls": icons or {"normal_icon_url": "", "selected_icon_url": ""},
    }


class Situation:
    def __init__(self, drones: DroneService) -> None:
        self.drones = drones

    def snapshot(self, user: dict, own_serial: str) -> dict:
        """``{"list": [...], "positions": {sn: host}}`` für eine Fernsteuerung."""

        incident_ids = [
            item["id"] for item in self.drones.incidents.visible(user, status="running")
        ]
        groups: dict[str, dict] = {}
        positions: dict[str, dict] = {}

        def add(group: str, role: str, entry: dict, position: dict | None) -> None:
            groups.setdefault(group, {"hosts": [], "parents": []})[role].append(entry)
            if position:
                positions[entry["sn"]] = position

        controllers: set[str] = set()
        for serial in self.drones.active_serials(incident_ids):
            device = self.drones.device(serial)
            if device is None or device["blocked"]:
                continue
            gateway = device["gateway_serial"]
            if own_serial in (serial, gateway):
                continue
            controller = self.drones.device(gateway) if gateway else None
            if controller and not controller["blocked"]:
                state = self.drones.state(gateway)
                if state["online"] and gateway not in controllers:
                    controllers.add(gateway)
                    add(gateway, "parents", self._device_entry(controller, DOMAIN_CONTROLLER),
                        _position(state))
            state = self.drones.state(serial)
            if state["online"]:
                add(gateway or serial, "hosts", self._device_entry(device, DOMAIN_AIRCRAFT),
                    _position(state))

        for username, person in sorted(self.drones.shared_positions(incident_ids).items()):
            # Kein Benutzername an die Fernsteuerung, nur eine feste Kennung.
            serial = str(uuid.uuid5(uuid.NAMESPACE_URL, f"open-bos:person:{username}"))
            # Ändert sich das Alter, lädt Pilot die Liste einmal je Minute neu.
            minutes = person["age"] // 60
            name = f"{person['name']} · Stand vor {minutes} min" if minutes else person["name"]
            add(serial, "parents",
                _entry(serial, name, DOMAIN_CONTROLLER, PERSON_TYPE, 0, PERSON_ICONS),
                _position(person))

        return {"list": [groups[key] for key in sorted(groups)], "positions": positions}

    @staticmethod
    def _device_entry(device: dict, domain: str) -> dict:
        return _entry(
            device["serial"], device["name"] or device["model"], domain,
            device["model_type"], device["model_sub_type"],
        )


def _message(code: str, data: dict, now: int) -> dict:
    return {"biz_code": code, "version": "1.0", "timestamp": now, "data": data}


def changes(old: list, new: dict, now: int) -> list[dict]:
    """Meldungen für den WebSocket: ggf. neue Liste, dann alle Positionen.

    ``old`` ist die zuletzt gemeldete Liste.
    """

    messages = [] if old == new["list"] else [_message("device_update_topo", {}, now)]
    return messages + [
        _message("device_osd", {"sn": serial, "host": host}, now)
        for serial, host in new["positions"].items()
    ]
