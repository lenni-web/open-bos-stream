"""Einsatzdaten für die Oberfläche zusammenstellen.

Ein Einsatz verbindet mehrere Bereiche: Wehren und Personen
(``IncidentService``), Drohnen und Flugdaten (DJI), Checklisten, Karte,
Gastlinks und Aufnahmen. Hier wird daraus die Ansicht einer Person mit ihren
Rechten. Alle Mitarbeiter kommen über den Konstruktor
(``api/deps.py:incident_views``), damit Tests sie gezielt ersetzen können.
"""

from __future__ import annotations

from pathlib import Path

from open_bos_stream.auth.guest_access import can_use_source
from open_bos_stream.auth.permissions import OPERATE
from open_bos_stream.checklists.service import ChecklistService
from open_bos_stream.incidents.map import IncidentMap
from open_bos_stream.incidents.marks import IncidentMarks
from open_bos_stream.incidents.service import IncidentService

SUMMARY_FIELDS = (
    "id", "code", "title", "keyword", "address", "alarm_at", "ended_at",
    "status", "status_label", "lead_organization_id", "organization_ids",
    "latitude", "longitude", "exercise",
)
CHECKLIST_FIELDS = ("id", "title", "total", "done", "open_required", "items", "template_id")
MAP_ITEM_FIELDS = ("id", "name", "status", "status_label", "assignee", "note", "updated_at", "updated_by")
MARK_FIELDS = ("id", "kind", "symbol", "title", "label", "note", "latitude", "longitude", "origin",
               "origin_label", "snapshot", "created_at", "created_by")


class IncidentViews:
    def __init__(
        self,
        *,
        incidents: IncidentService,
        drones,
        config,
        guest_links,
        media,
        recordings,
        snapshots,
    ) -> None:
        self.incidents = incidents
        self.drones = drones
        self.config = config
        self.guest_links = guest_links
        self.media_library = media
        self.recordings = recordings
        self.snapshots = snapshots

    # -----------------------------------------------------
    # Drohnen aus der Konfiguration
    # -----------------------------------------------------

    def source(self, source_id: str):
        return next((item for item in self.config.sources if item.id == source_id), None)

    def usable_sources(self, user: dict) -> list:
        """Aktive Drohnen, die die Person Einsätzen zuordnen darf."""

        return [
            item for item in self.config.sources
            if item.enabled and can_use_source(user, item, "drones", OPERATE)
        ]

    # -----------------------------------------------------
    # Übersicht und Detail
    # -----------------------------------------------------

    def summary(self, incident: dict) -> dict:
        return {key: incident[key] for key in SUMMARY_FIELDS} | {
            "lead_name": self.incidents._org_name(incident["lead_organization_id"]),
            "source_count": len(self.incidents.active_source_ids(incident["id"]))
            + sum(1 for item in self.drones.assignments(incident["id"]) if item["active"]),
        }

    def organization_names(self) -> dict[int, str]:
        return {
            item["id"]: item["short_name"] or item["name"]
            for item in self.incidents.all_organizations()
        }

    def media(self, incident: dict) -> list[dict]:
        return self.incidents.media(incident, self.media_library.list())

    def media_file(self, item: dict) -> Path | None:
        library = self.snapshots if item["type"] == "snapshot" else self.recordings
        return library.get_file(item["name"])

    def _map_items(self, incident: dict) -> list[dict]:
        """Quadranten mit geschätztem überflogenem Anteil (Prozent oder None)."""

        items = IncidentMap(self.incidents).items(incident["id"])
        covered = self.drones.coverage(incident, items)["items"] if items and self.drones.assignments(
            incident["id"]) else {}
        return [
            {key: item[key] for key in MAP_ITEM_FIELDS} | {"coverage": covered.get(str(item["id"]))}
            for item in items
        ]

    def detail(self, user: dict, incident_id: int) -> dict:
        service = self.incidents
        incident = service.require(user, incident_id)
        names = self.organization_names()
        can_edit = service.can_edit(user, incident)
        checklists = ChecklistService(service)
        sources = []
        for entry in service.sources(incident_id):
            current = self.source(entry["source_id"])
            sources.append(entry | {
                "name": current.name if current else entry["source_name"],
                "drone_type": current.drone_type if current else "",
                "exists": current is not None,
                "can_remove": service.can_remove_unit(
                    user, incident, current.organization_id if current else None
                ),
            })
        assigned = set(service.active_source_ids(incident_id))
        detail = {
            "incident": incident | {
                "lead_name": names.get(incident["lead_organization_id"], "?"),
                "involved": [
                    entry | {
                        "name": names.get(entry["organization_id"], "?"),
                        "can_remove": service.can_remove_unit(user, incident, None),
                    }
                    for entry in incident["involved"]
                ],
            },
            "participants": service.participants(incident_id),
            "organization_history": [
                entry | {
                    "name": names.get(entry["organization_id"], "?"),
                    # Beendet, weil diese Wehr die Führung übernommen hat.
                    "became_lead": bool(entry["removed_at"])
                    and entry["organization_id"] == incident["lead_organization_id"],
                }
                for entry in service.organization_history(incident_id)
            ],
            "sources": sources,
            "log": service.log(incident_id),
            "checklists": [
                {key: item[key] for key in CHECKLIST_FIELDS}
                for item in checklists.for_incident(incident_id)
            ],
            "map_items": self._map_items(incident),
            "marks": [
                {key: item[key] for key in MARK_FIELDS}
                for item in IncidentMarks(service).items(incident_id)
            ],
            "flights": self.drones.incident_flights(user, incident_id),
            "media": self.media(incident),
            "telemetry": self.drones.summary(incident_id),
            "dji_drones": self.drones.deployed(incident_id),
            "can": {
                "edit": can_edit,
                "administer": service.can_administer(user, incident),
                "guest_links": can_edit and service.can_manage_guest_links(user, incident),
            },
        }
        if can_edit:
            detail["organizations"] = service.all_organizations()
            detail["candidates"] = service.candidates(incident)
            detail["available_sources"] = [
                {"id": item.id, "name": item.name, "drone_type": item.drone_type}
                for item in self.usable_sources(user)
                if not item.dji_serial and item.id not in assigned
            ]
            detail["checklist_templates"] = [
                {"id": item["id"], "title": item["title"], "item_count": item["item_count"]}
                for item in checklists.visible_templates(user)
                if not item["archived"]
            ]
            detail["guest_links"] = [
                link.public() for link in self.guest_links.list()
                if link.incident_id == incident_id
            ] if detail["can"]["guest_links"] else []
        return detail

    # -----------------------------------------------------
    # Einsatzpaket
    # -----------------------------------------------------

    def export_files(self, incident: dict) -> dict[str, list[tuple[dict, Path]]]:
        files: dict[str, list[tuple[dict, Path]]] = {"videos": [], "snapshots": []}
        for item in self.media(incident):
            path = self.media_file(item)
            if path is not None:
                files["snapshots" if item["type"] == "snapshot" else "videos"].append((item, path))
        return files

    def export_overview(self, user: dict, incident_id: int) -> dict:
        """Was im Paket läge, mit Größen."""

        incident = self.incidents.require_exportable(user, incident_id)
        return {
            key: {"count": len(items), "bytes": sum(path.stat().st_size for _, path in items)}
            for key, items in self.export_files(incident).items()
        } | {"telemetry": bool(self.drones.summary(incident_id))}
