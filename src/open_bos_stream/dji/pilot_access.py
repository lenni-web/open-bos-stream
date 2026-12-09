"""Zugang der Karte in DJI Pilot 2: Token ausstellen und prüfen.

Pilot 2 sendet kein Sitzungs-Cookie, sondern einen Token aus ``/dji``. Er
gehört zu einem Konto und einer Fernsteuerung; beides wird bei jedem Zugriff
neu geprüft (Konto aktiv, Gerät nicht gesperrt, Recht zum Bedienen).
"""

from __future__ import annotations

from open_bos_stream.auth.permissions import OPERATE, anywhere, may
from open_bos_stream.dji import accounts
from open_bos_stream.incidents.service import IncidentError

TOKEN_PURPOSE = "pilot"
# Länger als eine Sitzung: Während eines langen Einsatzes darf die Karte nicht
# unbemerkt stehen bleiben. Entzug: Gerät sperren oder Konto deaktivieren.
TOKEN_SECONDS = 7 * 24 * 60 * 60


class PilotAccess:
    def __init__(self, auth, dji) -> None:
        self.auth = auth
        self.dji = dji

    def issue_token(self, user: dict, serial: str) -> dict:
        """Token, mit dem diese Fernsteuerung die Karte abruft, und Anzeigename."""

        serial = serial.strip()
        settings = self.dji.load_config()
        if not settings.licensed or not accounts.SERIAL.match(serial):
            raise IncidentError("Für diese Fernsteuerung gibt es keine Karte.")
        drones = self.dji.drones()
        drones.register_controller(user, serial)
        token = self.auth.create_token(
            user, purpose=TOKEN_PURPOSE, claims={"serial": serial}, seconds=TOKEN_SECONDS)
        # Pilot 2 zeigt den Namen an und stellt ihn gezeichneten Elementen
        # voran: die Wehr, nicht die Person (geteiltes Gerät).
        return {"token": token, "user_name": drones.unit_name(serial) or settings.platform_name}

    def session(self, token: str | None) -> tuple[dict, dict] | None:
        """Konto und Fernsteuerung eines Tokens, oder None ohne Zugang."""

        if not self.dji.load_config().licensed:
            return None
        user = self.auth.verify_token(token, purpose=TOKEN_PURPOSE)
        if user is None:
            return None
        serial = self.auth.token_claim(token, "serial")
        device = self.dji.drones().device(str(serial or ""))
        if device is None or device["kind"] != "controller" or device["blocked"]:
            return None
        if device["organization_id"]:
            if not may(user, "drones", OPERATE, device["organization_id"]):
                return None
        elif not anywhere(user, "drones", OPERATE):
            return None
        return user, device

    def workspace(self) -> str:
        return self.dji.load_config().workspace()
