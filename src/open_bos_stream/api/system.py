"""Systemseite: Zustand, Datensicherung, Streamer-Protokoll, Neustart."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from starlette.concurrency import run_in_threadpool

from open_bos_stream.api.deps import (
    Health,
    LoadHistoryDep,
    SystemAdministration,
    SystemInfo,
)
from open_bos_stream.auth.roles import SERVER_ADMIN, SUPERADMIN
from open_bos_stream.core.installation import (
    installation_profile,
    server_access_settings,
)
from open_bos_stream.system.backup_status import backup_health

router = APIRouter(
    dependencies=[SERVER_ADMIN],
    prefix="/system",
    tags=["System"],
)


@router.get("/health")
async def system_health(health: Health):
    return await run_in_threadpool(health.health)


@router.get("/info")
async def system_info(info: SystemInfo):
    return await run_in_threadpool(_system_info_payload, info)


@router.get("/load-history")
async def system_load_history(history: LoadHistoryDep):
    """CPU und Arbeitsspeicher der letzten Stunde (nur im Arbeitsspeicher)."""

    return history.snapshot()


@router.get("/backup")
async def system_backup():
    return await run_in_threadpool(backup_health)


@router.get("/stream-log")
async def stream_log(administration: SystemAdministration):
    try:
        content = await run_in_threadpool(administration.stream_log)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "stream_log_unavailable",
                "message": f"Stream-Protokoll konnte nicht gelesen werden: {exc}",
            },
        ) from exc
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "content": content,
    }


@router.post("/reboot", dependencies=[SUPERADMIN])
async def reboot_system(administration: SystemAdministration):
    try:
        await run_in_threadpool(administration.schedule_reboot)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "reboot_failed",
                "message": f"Server-Neustart konnte nicht ausgelöst werden: {exc}",
            },
        ) from exc
    return {
        "success": True,
        "message": "Server-Neustart wurde für in wenigen Sekunden eingeplant.",
    }


def _system_info_payload(service) -> dict:
    info = service.info().model_dump()
    info["installation_profile"] = installation_profile()
    info["server_access"] = server_access_settings()
    return info
