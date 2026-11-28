"""Empfangsstelle für das Livebild einer DJI-Drohne.

Das Bild kommt auch bei Steuerung über die Cloud per RTMP an. Dafür braucht
es einen Eintrag in der Streamkonfiguration (Pfad, Sende-Schlüssel, Profil,
Wehr). Open BOS legt ihn selbst an und führt ihn mit der Drohne; im
Drohnen-Editor erscheint er nicht (``dji_serial`` gesetzt).
"""

from __future__ import annotations

from open_bos_stream.core.models import AppConfig, SourceConfig


def receiver_id(serial: str) -> str:
    return f"dji-{''.join(char for char in serial if char.isalnum())[-10:].lower()}"


def keep_receivers(stored: list[SourceConfig], incoming: list[SourceConfig]) -> tuple[list, list, list]:
    """Beim Speichern des Editors: verwaltete Einträge bleiben unverändert.

    Rückgabe: (gespeicherte ohne verwaltete, eingereichte ohne verwaltete,
    verwaltete).
    """

    managed = [item for item in stored if item.dji_serial]
    ids = {item.id for item in managed}
    return (
        [item for item in stored if item.id not in ids],
        [item for item in incoming if item.id not in ids and not item.dji_serial],
        managed,
    )


class Receivers:
    def __init__(self, apply_service, config: AppConfig) -> None:
        self.apply_service = apply_service
        self.config = config

    def get(self, source_id: str | None) -> SourceConfig | None:
        return next((item for item in self.config.sources if item.id == source_id), None)

    def save(self, device: dict, **changes) -> str:
        """Anlegen bzw. ändern; Name und Wehr folgen der Drohne beim Anlegen."""

        current = self.get(device["source_id"])
        if current is None:
            data = {
                "id": receiver_id(device["serial"]),
                "name": device["name"] or device["model"],
                "drone_type": device["model"],
                "type": "rtmp",
                "organization_id": device["organization_id"],
            }
            current = self.get(data["id"])
        if current is not None:
            data = current.model_dump()
        data.update(changes, dji_serial=device["serial"])
        source = SourceConfig.model_validate(data)
        if current is None or source.model_dump() != current.model_dump():
            self.apply_service.update_source(source.id, source)
        return source.id

    def remove(self, source_id: str | None) -> None:
        source = self.get(source_id)
        if source is not None and source.dji_serial:
            self.apply_service.update_source(source.id, None)
