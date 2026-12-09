"""Gastlinks verwalten: wer sie anlegen, sehen und sperren darf, und wann
ein Link noch gilt.

Die Speicherung liegt in ``auth/guest_links.py``, die Rechte eines Gasts
auf Drohnen in ``auth/guest_access.py``. Verstöße melden die Ausnahmen
unten; ``api/errors.py`` bildet sie auf Statuscodes ab.
"""

from __future__ import annotations

from open_bos_stream.auth.guest_access import can_use_source
from open_bos_stream.auth.guest_links import GuestLink, GuestLinkError
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.permissions import OPERATE, has_server, may


class GuestLinkAccessError(GuestLinkError):
    """Der Gastlink gehört zu einer anderen Organisation (403)."""


class GuestLinkNotFoundError(GuestLinkError):
    """Diesen Gastlink gibt es nicht (404)."""


class GuestLinkAdmin:
    def __init__(self, links, config, incidents) -> None:
        self.links = links
        self.config = config
        self.incidents = incidents

    # -----------------------------------------------------
    # Rechte
    # -----------------------------------------------------

    @staticmethod
    def may_manage(user: dict, link: GuestLink) -> bool:
        """Wer Gastlinks in der Wehr des Links anlegen darf, verwaltet sie auch."""

        if link.organization_id is None:
            return has_server(user) or link.created_by == user.get("username")
        return has_server(user) or may(user, "guestlinks", OPERATE, link.organization_id)

    def manageable(self, user: dict) -> list[GuestLink]:
        """Gastlinks, die dieses Konto verwaltet (ohne Einsatz-Gastlinks).

        Einsatz-Gastlinks verwaltet der Einsatz selbst.
        """

        return [
            link for link in self.links.list()
            if link.incident_id is None and self.may_manage(user, link)
        ]

    # -----------------------------------------------------
    # Anlegen und Sperren
    # -----------------------------------------------------

    def create(self, user: dict, label: str, source_ids: list[str], hours: float):
        """Gastlink für eingeschaltete Drohnen der eigenen Wehr anlegen.

        Der Link gehört zur Wehr der ersten gewählten Drohne mit Wehr.
        Gibt Link und Token zurück; der Token wird nur hier ausgeliefert.
        """

        enabled = {source.id: source for source in self.config.sources if source.enabled}
        if any(item not in enabled for item in source_ids):
            raise GuestLinkError("Unbekannte oder deaktivierte Drohne ausgewählt.")
        chosen = [enabled[item] for item in source_ids]
        if not all(can_use_source(user, source, "guestlinks", OPERATE) for source in chosen):
            raise GuestLinkAccessError("Gastlinks nur für Drohnen der eigenen Organisation.")
        organization_id = next(
            (source.organization_id for source in chosen if source.organization_id),
            None,
        )
        return self.links.create(
            label=label,
            source_ids=source_ids,
            hours=hours,
            created_by=audit_name(user),
            organization_id=organization_id,
        )

    def revoke(self, user: dict, link_id: str) -> GuestLink:
        existing = next((link for link in self.links.list() if link.id == link_id), None)
        if existing is not None and not self.may_manage(user, existing):
            raise GuestLinkAccessError("Dieser Gastlink gehört zu einer anderen Organisation.")
        try:
            return self.links.revoke(link_id, audit_name(user))
        except KeyError as exc:
            raise GuestLinkNotFoundError("Gastlink wurde nicht gefunden.") from exc

    # -----------------------------------------------------
    # Öffnen
    # -----------------------------------------------------

    def usable(self, token: str) -> tuple[GuestLink, dict | None] | None:
        """Gültiger Link zum Token mit seinem Einsatz, sonst None.

        Ein Einsatz-Gastlink gilt nur, solange der Einsatz läuft.
        """

        link = self.links.find_by_token(token)
        if link is None:
            return None
        incident = None
        if link.incident_id is not None:
            incident = self.incidents.get(link.incident_id)
            if incident is None or incident["status"] != "running":
                return None
        return link, incident

    # -----------------------------------------------------
    # Anzeige
    # -----------------------------------------------------

    def source_names(self) -> dict[str, str]:
        return {source.id: source.name for source in self.config.sources}

    def describe(self, link: GuestLink) -> dict:
        data = link.public()
        names = self.source_names()
        data["sources"] = [
            {"id": source_id, "name": names.get(source_id, source_id)}
            for source_id in link.source_ids
        ]
        return data
