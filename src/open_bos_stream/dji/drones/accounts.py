"""Konten der Fernsteuerungen und Anzeigename der Wehr in Pilot 2.

Mixin von ``DroneService`` (``dji/service.py``); nutzt dessen Zustand.
"""

from __future__ import annotations

from sqlalchemy import update

from open_bos_stream.auth.permissions import (
    OPERATE,
    allowed_orgs,
    has_server,
    may,
)
from open_bos_stream.db.schema import (
    dji_devices,
)
from open_bos_stream.incidents.service import (
    IncidentAccessError,
    IncidentError,
)


class DroneAccounts:
    def register_controller(self, user: dict, serial: str) -> None:
        """Darf dieses Konto den Broker-Zugang dieser Fernsteuerung erhalten?

        Der Zugang hängt an der Seriennummer, nicht am Benutzer. Ist die
        Fernsteuerung einer Wehr zugeordnet, melden nur deren Drohnenteams
        sie an.
        """

        with self._lock:
            device = self.device(serial)
            if device is None:
                self._upsert(serial, "controller", {}, None, self.clock())
                device = self.device(serial)
            if device["kind"] != "controller":
                raise IncidentError("Diese Seriennummer gehört zu einer Drohne.")
            if device["blocked"]:
                raise IncidentAccessError("Diese Fernsteuerung ist gesperrt.")
            operate = allowed_orgs(user, "drones", OPERATE)
            if device["organization_id"]:
                if not may(user, "drones", OPERATE, device["organization_id"]):
                    raise IncidentAccessError("Diese Fernsteuerung gehört zu einer anderen Wehr.")
            elif operate is not None and not has_server(user) and len(operate) == 1:
                with self._engine.begin() as connection:
                    connection.execute(
                        update(dji_devices).where(dji_devices.c.serial == serial)
                        .values(organization_id=next(iter(operate)))
                    )
            # Wer sich anmeldet, gilt bis zur nächsten Anmeldung als Pilot.
            self.note_operator(user, serial)

    def unit_name(self, serial: str) -> str:
        """Kurzname der Wehr einer Fernsteuerung für Pilot 2 (leer ohne Wehr).

        Pilot 2 zeigt ihn in der Cloud-Verbindung und vor gezeichneten
        Elementen; ein persönlicher Name passte nicht zu einem geteilten Gerät.
        """

        device = self.device(serial)
        if device is None or not device["organization_id"]:
            return ""
        organization = self.org.organization(device["organization_id"])
        if not organization:
            return ""
        # Kurz, weil Pilot 2 wenig Platz hat; ohne Kurznamen der volle Name.
        return organization["short_name"] or organization["name"]
