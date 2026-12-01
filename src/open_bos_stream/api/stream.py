"""Interner Streamer: Status, Start und Stopp."""

from __future__ import annotations

from fastapi import APIRouter

from open_bos_stream.api.deps import Stream
from open_bos_stream.auth.roles import SERVER_ADMIN, VIEWER

router = APIRouter(
    prefix="/stream",
    tags=["Stream"],
)


@router.get("/status", dependencies=[VIEWER])
async def status(stream: Stream):
    return {
        "running": stream.running,
        "pid": stream.pid,
        "passthrough": not stream.managed,
        "controllable": stream.managed,
    }


@router.post("/start", dependencies=[SERVER_ADMIN])
async def start(stream: Stream):
    try:
        running = stream.start()
    except RuntimeError as exc:
        return {"success": False, "error": str(exc)}
    return {"success": running, "running": running}


@router.post("/stop", dependencies=[SERVER_ADMIN])
async def stop(stream: Stream):
    try:
        stopped = stream.stop()
    except RuntimeError as exc:
        return {"success": False, "running": stream.running, "error": str(exc)}
    return {"success": stopped, "running": stream.running}
