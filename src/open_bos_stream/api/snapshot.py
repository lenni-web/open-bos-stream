"""
Snapshot API
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import Config, EventLog, SnapshotFiles, Snapshots, User
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.media_access import (
    media_organization,
    require_capture_access,
    require_media_access,
    visible_media,
)
from open_bos_stream.auth.permissions import VIEW
from open_bos_stream.auth.roles import CAPTURE, need

# Drohnenteams lösen Snapshots aus und sehen das Archiv für die Drohnen
# ihrer Wehr (auth/media_access.py).
router = APIRouter(
    prefix="/snapshot",
    tags=["Snapshot"],
)

# Fehlende Dateien beantworten diese Routen bisher mit 200 und
# success=False (anders als die Aufnahmen); die Oberfläche erwartet das.
NOT_FOUND = {"success": False, "error": "Datei nicht gefunden"}


class ProtectionRequest(BaseModel):
    protected: bool


@router.post("/sources/{source_id}", dependencies=[CAPTURE])
async def create(source_id: str, user: User, service: Snapshots, config: Config, events: EventLog):
    """Neuen Snapshot einer Drohne erstellen."""

    require_capture_access(user, source_id, config)
    try:
        filename = await run_in_threadpool(service.create, source_id)
    except (RuntimeError, TimeoutError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "snapshot_creation_failed",
                "message": str(exc),
            },
        ) from exc
    events.record(
        "info",
        f"📸 Snapshot erstellt · {filename.name}",
        actor=audit_name(user),
        organization_id=media_organization(filename.name, config),
    )
    return {
        "success": True,
        "filename": filename.name,
        "status": service.status,
    }


@router.get("/files", dependencies=[need(("media", VIEW))])
async def files(user: User, library: SnapshotFiles, config: Config):
    """Snapshots der Drohnen, die dieses Konto verwalten darf."""

    return visible_media(user, library.list(), config)


@router.get("/download/{filename}", dependencies=[need(("media", VIEW))])
async def download(filename: str, user: User, library: SnapshotFiles, config: Config):
    """Snapshot herunterladen."""

    require_media_access(user, filename, config)
    file = library.get_file(filename)
    if file is None:
        return NOT_FOUND
    return FileResponse(path=file, filename=file.name, media_type="image/jpeg")


@router.get("/view/{filename}", dependencies=[need(("media", VIEW))])
async def view(filename: str, user: User, library: SnapshotFiles, config: Config):
    """Snapshot anzeigen."""

    require_media_access(user, filename, config)
    file = library.get_file(filename)
    if file is None:
        return NOT_FOUND
    return FileResponse(path=file, media_type="image/jpeg")


@router.delete("/{filename}", dependencies=[need(("media", VIEW))])
async def delete(filename: str, user: User, library: SnapshotFiles, config: Config, events: EventLog):
    """Snapshot löschen."""

    require_media_access(user, filename, config, level="admin")
    success = library.delete(filename)
    if success:
        events.record(
            "warning",
            f"🗑 Snapshot gelöscht · {filename}",
            actor=audit_name(user),
            organization_id=media_organization(filename, config),
        )
    return {"success": success}


@router.put("/{filename}/protected", dependencies=[need(("media", VIEW))])
async def set_protected(
    filename: str, payload: ProtectionRequest, user: User, library: SnapshotFiles, config: Config,
):
    """Snapshot vor automatischer Bereinigung schützen oder freigeben."""

    require_media_access(user, filename, config, level="operate")
    if not library.set_protected(filename, payload.protected):
        raise HTTPException(status_code=404, detail="Snapshot nicht gefunden.")
    return {"success": True, "protected": payload.protected}
