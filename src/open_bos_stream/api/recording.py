"""
Recording API
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import Config, EventLog, Playback, RecordingFiles, Recordings, User
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.media_access import (
    media_organization,
    require_capture_access,
    require_media_access,
    visible_media,
)
from open_bos_stream.auth.permissions import VIEW
from open_bos_stream.auth.roles import CAPTURE, need
from open_bos_stream.recording.playback import PlaybackPreparationError

# Drohnenteams steuern die Aufnahme und sehen das Archiv für die Drohnen
# ihrer Wehr (auth/media_access.py).
logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/recording",
    tags=["Recording"],
)

NOT_FOUND = "Aufnahme nicht gefunden."


class ProtectionRequest(BaseModel):
    protected: bool


async def _control(action, service, source_id: str, user: dict, config) -> dict:
    require_capture_access(user, source_id, config)
    try:
        # Das Öffnen des Hauptstreams kann einige Sekunden dauern und darf
        # die übrigen Anfragen nicht blockieren.
        await run_in_threadpool(lambda: action(source_id=source_id, actor=audit_name(user)))
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    status = next((item for item in service.statuses() if item.source_id == source_id), None)
    return {"success": True, "status": status}


@router.post("/sources/{source_id}/start", dependencies=[CAPTURE])
async def start(source_id: str, user: User, service: Recordings, config: Config):
    return await _control(service.start, service, source_id, user, config)


@router.post("/sources/{source_id}/stop", dependencies=[CAPTURE])
async def stop(source_id: str, user: User, service: Recordings, config: Config):
    return await _control(service.stop, service, source_id, user, config)


@router.get("/files", dependencies=[need(("media", VIEW))])
async def files(user: User, library: RecordingFiles, config: Config):
    return visible_media(user, library.list(), config)


def _file(library, filename: str):
    file = library.get_file(filename)
    if file is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return file


@router.get("/download/{filename}", dependencies=[need(("media", VIEW))])
async def download(filename: str, user: User, library: RecordingFiles, config: Config):
    require_media_access(user, filename, config)
    file = _file(library, filename)
    return FileResponse(path=file, filename=file.name, media_type="video/mp4")


@router.get("/play/{filename}", dependencies=[need(("media", VIEW))])
async def play(filename: str, user: User, library: RecordingFiles, config: Config):
    require_media_access(user, filename, config)
    return FileResponse(path=_file(library, filename), media_type="video/mp4")


@router.get("/play-compatible/{filename}", dependencies=[need(("media", VIEW))])
async def play_compatible(
    filename: str, user: User, library: RecordingFiles, playback: Playback, config: Config,
):
    """Liefert eine vollständig abgeschlossene, browserkompatible MP4-Datei."""

    require_media_access(user, filename, config)
    file = _file(library, filename)
    try:
        compatible = await run_in_threadpool(playback.prepare, file)
    except PlaybackPreparationError as exc:
        # FFmpeg-Ausgabe enthält Serverpfade: nur ins Protokoll.
        logger.warning("Aufnahme %s nicht aufbereitet: %s", file.name, exc)
        raise HTTPException(
            status_code=422,
            detail=(
                "Die Aufnahme konnte für den Browser nicht aufbereitet werden. "
                "Bitte herunterladen und lokal abspielen."
            ),
        ) from exc
    return FileResponse(path=compatible, media_type="video/mp4", filename=None)


@router.delete("/{filename}", dependencies=[need(("media", VIEW))])
async def delete(
    filename: str, user: User, library: RecordingFiles, playback: Playback,
    config: Config, events: EventLog,
):
    require_media_access(user, filename, config, level="admin")
    file = library.get_file(filename)
    success = library.delete(filename)
    if success:
        events.record(
            "warning",
            f"🗑 Aufnahme gelöscht · {filename}",
            actor=audit_name(user),
            organization_id=media_organization(filename, config),
        )
    if success and file is not None:
        await run_in_threadpool(playback.remove, file)
    return {"success": success}


@router.put("/{filename}/protected", dependencies=[need(("media", VIEW))])
async def set_protected(
    filename: str, payload: ProtectionRequest, user: User, library: RecordingFiles, config: Config,
):
    """Aufnahme vor automatischer Bereinigung schützen oder freigeben."""

    require_media_access(user, filename, config, level="operate")
    if not library.set_protected(filename, payload.protected):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return {"success": True, "protected": payload.protected}
