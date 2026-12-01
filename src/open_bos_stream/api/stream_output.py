"""Weiterleitungen an externe Ziele (Superadmin)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from open_bos_stream.api.deps import EventLog, StreamOutputs, User
from open_bos_stream.auth.identity import audit_name
from open_bos_stream.auth.roles import SUPERADMIN

router = APIRouter(
    dependencies=[SUPERADMIN],
    prefix="/stream-output",
    tags=["Stream Output"],
)


@router.get("/status")
async def status(outputs: StreamOutputs):
    return outputs.status


@router.post("/{name}/start")
async def start(name: str, user: User, outputs: StreamOutputs, events: EventLog):
    try:
        outputs.start(name)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stream_output_start_failed",
                "message": str(exc),
            },
        ) from exc
    events.record("success", f"📺 Weiterleitung „{name}“ gestartet", actor=audit_name(user))
    return {"success": True}


@router.post("/{name}/stop")
async def stop(name: str, user: User, outputs: StreamOutputs, events: EventLog):
    try:
        outputs.stop(name)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "stream_output_stop_failed",
                "message": str(exc),
            },
        ) from exc
    events.record("info", f"📺 Weiterleitung „{name}“ gestoppt", actor=audit_name(user))
    return {"success": True}


@router.post("/stop-all")
async def stop_all(outputs: StreamOutputs):
    outputs.stop_all()
    return {"success": True}
