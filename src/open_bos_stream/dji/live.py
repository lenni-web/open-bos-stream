"""Livebild einer DJI-Drohne über die Cloud API starten und stoppen.

Der Server schickt der Fernsteuerung ``live_start_push`` mit der
RTMP-Empfangsadresse der verknüpften Drohne. Die Adresse enthält den
Sende-Schlüssel: Sie wird weder protokolliert noch aufgezeichnet.
"""

from __future__ import annotations

import json
import logging
import secrets
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

from open_bos_stream.incidents.service import IncidentError


logger = logging.getLogger(__name__)

ANSWER_SECONDS = 15
RETRY_SECONDS = 60
# Hauptkamera laut Cloud-API-Doku, falls die Fernsteuerung (noch) keine meldet.
DEFAULT_CAMERAS = {(77, 0): "66-0-0", (77, 1): "67-0-0"}
RUNNING = ("starting", "live")
# video_quality laut Cloud-API-Doku.
QUALITIES = {0: "Automatisch", 1: "Flüssig", 2: "Standard", 3: "HD", 4: "Ultra-HD"}
LENSES = {"normal": "Standard", "wide": "Weitwinkel", "zoom": "Zoom", "thermal": "Wärmebild", "ir": "Wärmebild"}
# Falls die Fernsteuerung keine umschaltbaren Linsen meldet. Wärmebild heißt
# in der Cloud API "ir". Die Linse wählt der Pilot in Pilot 2; das Livebild
# folgt ihr. live_lens_change beantwortet Pilot 2 nicht (Mavic 3T, 12/2026).
DEFAULT_LENSES = {(77, 0): ["wide", "zoom"], (77, 1): ["wide", "zoom", "ir"]}


class LiveControl:
    def __init__(self) -> None:
        self.capacity: dict[str, dict] = {}
        self.streams: dict[str, dict] = {}
        # Qualitätswechsel laufender Streams, auf deren Antwort gewartet wird:
        # tid -> (Drohne, Zeitpunkt).
        self.pending: dict[str, tuple[str, datetime]] = {}

    def note_capacity(self, controller_serial: str, data: dict) -> None:
        """``live_capacity`` aus der Zustandsmeldung der Fernsteuerung."""

        capacity = data.get("live_capacity")
        if not isinstance(capacity, dict):
            return
        for entry in capacity.get("device_list") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("sn"), str):
                continue
            self.capacity[entry["sn"]] = entry

    def _cameras(self, aircraft: dict) -> list[dict]:
        """Gemeldete Kameras, die Nutzlast zuerst."""

        cameras = [
            item for item in (self.capacity.get(aircraft["serial"]) or {}).get("camera_list") or []
            if isinstance(item, dict) and isinstance(item.get("camera_index"), str)
        ]
        # 39-… ist die Frontkamera für den Piloten, nicht die Nutzlast.
        cameras.sort(key=lambda item: item["camera_index"].startswith("39-"))
        return cameras

    def lenses(self, aircraft: dict) -> list[str]:
        cameras = self._cameras(aircraft)
        for video in (cameras[0].get("video_list") or []) if cameras else []:
            if isinstance(video, dict):
                found = [item for item in video.get("switchable_video_types") or [] if item in LENSES]
                if found:
                    return found
        return DEFAULT_LENSES.get((aircraft["model_type"], aircraft["model_sub_type"] or 0), [])

    def video_id(self, aircraft: dict) -> str:
        cameras = self._cameras(aircraft)
        if cameras:
            videos = [
                video for video in cameras[0].get("video_list") or []
                if isinstance(video, dict) and isinstance(video.get("video_index"), str)
            ]
            index = videos[0]["video_index"] if videos else "normal-0"
            return f"{aircraft['serial']}/{cameras[0]['camera_index']}/{index}"
        camera = DEFAULT_CAMERAS.get((aircraft["model_type"], aircraft["model_sub_type"] or 0))
        if camera is None:
            raise IncidentError("Die Fernsteuerung meldet noch keine Kamera dieser Drohne.")
        return f"{aircraft['serial']}/{camera}/normal-0"

    @staticmethod
    def rtmp_url(host: str, source) -> str:
        if not host:
            raise IncidentError("Die Serveradresse für das Livebild ist nicht eingerichtet.")
        url = f"rtmp://{host}:1935/{source.id}"
        token = getattr(source, "publish_token", None)
        return f"{url}?token={quote(token, safe='')}" if token else url

    @staticmethod
    def _command(controller: str, method: str, data: dict, now: datetime) -> tuple[str, str, str]:
        tid = str(uuid.UUID(bytes=secrets.token_bytes(16), version=4))
        payload = json.dumps({
            "tid": tid, "bid": tid, "method": method,
            "timestamp": int(now.timestamp() * 1000), "data": data,
        })
        return f"thing/product/{controller}/services", payload, tid

    def start(self, aircraft: dict, source, host: str, *, incident_id: int | None,
              now: datetime) -> tuple[str, str]:
        if not aircraft["gateway_serial"]:
            raise IncidentError("Zu dieser Drohne ist keine Fernsteuerung bekannt.")
        video_id = self.video_id(aircraft)
        topic, payload, tid = self._command(aircraft["gateway_serial"], "live_start_push", {
            "url_type": 1, "url": self.rtmp_url(host, source), "video_id": video_id,
            "video_quality": aircraft.get("live_quality") or 0,
        }, now)
        self.streams[aircraft["serial"]] = {
            "status": "starting", "tid": tid, "at": now, "video_id": video_id,
            "incident_id": incident_id, "hold": None, "message": "",
        }
        return topic, payload

    def adopt(self, aircraft: dict, *, incident_id: int | None, now: datetime) -> dict | None:
        """Ein schon laufendes Livebild übernehmen (nach einem Neustart des
        Servers sendet die Fernsteuerung weiter, der Speicher ist aber leer)."""

        try:
            video_id = self.video_id(aircraft)
        except IncidentError:
            return None
        stream = self.streams[aircraft["serial"]] = {
            "status": "live", "tid": None, "at": now, "video_id": video_id,
            "incident_id": incident_id, "hold": None, "message": "",
        }
        return stream

    def stop(self, aircraft: dict, *, now: datetime, hold: int | None = None) -> tuple[str, str] | None:
        """``hold``: Einsatz, in dem der Autostart nicht erneut starten soll."""

        stream = self.streams.get(aircraft["serial"])
        if not aircraft["gateway_serial"]:
            return None
        video_id = stream["video_id"] if stream else self.video_id(aircraft)
        topic, payload, tid = self._command(
            aircraft["gateway_serial"], "live_stop_push", {"video_id": video_id}, now)
        self.streams[aircraft["serial"]] = {
            "status": "stopped", "tid": tid, "at": now, "video_id": video_id,
            "incident_id": None, "hold": hold, "message": "",
        }
        return topic, payload

    def set_quality(self, aircraft: dict, quality: int, now: datetime) -> tuple[str, str]:
        """Qualität des laufenden Livebilds umschalten."""

        if not aircraft["gateway_serial"]:
            raise IncidentError("Zu dieser Drohne ist keine Fernsteuerung bekannt.")
        stream = self.streams.get(aircraft["serial"])
        video_id = stream["video_id"] if stream else self.video_id(aircraft)
        topic, payload, tid = self._command(
            aircraft["gateway_serial"], "live_set_quality",
            {"video_id": video_id, "video_quality": quality}, now)
        while len(self.pending) >= 100:
            del self.pending[next(iter(self.pending))]
        self.pending[tid] = (aircraft["serial"], now)
        if stream:
            stream["message"] = ""
        return topic, payload

    def reply(self, message: dict) -> tuple[str, dict] | None:
        """Antwort zu einem Startbefehl: ``(Drohne, Stand)`` bei Änderung."""

        data = message.get("data")
        result = data.get("result") if isinstance(data, dict) else None
        waiting = self.pending.pop(str(message.get("tid")), None)
        if waiting:
            serial, _ = waiting
            stream = self.streams.get(serial)
            if result != 0:
                logger.warning("Qualität von %s nicht umgeschaltet: Fehler %s.", serial, result)
                if stream:
                    stream["message"] = f"Qualität nicht umgeschaltet (Fehler {result})."
            return None
        for serial, stream in self.streams.items():
            if stream["tid"] != message.get("tid") or stream["status"] != "starting":
                continue
            if result == 0:
                stream.update(status="live", message="")
            else:
                stream.update(status="error", message=f"Die Fernsteuerung meldet Fehler {result}.")
            return serial, stream
        return None

    def offline(self, serial: str) -> None:
        stream = self.streams.get(serial)
        if stream and stream["status"] in RUNNING:
            stream.update(status="stopped", message="Verbindung zur Drohne unterbrochen.")

    def view(self, serial: str, now: datetime) -> dict:
        stream = self.streams.get(serial)
        if stream is None:
            return {"status": "stopped", "message": ""}
        if stream["status"] == "starting" and now - stream["at"] > timedelta(seconds=ANSWER_SECONDS):
            stream.update(status="error", message="Keine Antwort der Fernsteuerung.")
        for tid, (pending_serial, sent) in list(self.pending.items()):
            if pending_serial == serial and now - sent > timedelta(seconds=ANSWER_SECONDS):
                del self.pending[tid]
                stream["message"] = "Keine Antwort der Fernsteuerung zur Qualität."
        return {"status": stream["status"], "message": stream["message"]}

    def wants_autostart(self, serial: str, incident_id: int, now: datetime) -> bool:
        stream = self.streams.get(serial)
        if stream is None:
            return True
        if stream["hold"] == incident_id or self.view(serial, now)["status"] in RUNNING:
            return False
        return now - stream["at"] >= timedelta(seconds=RETRY_SECONDS)
