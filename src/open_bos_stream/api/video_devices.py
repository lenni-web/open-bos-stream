"""
Video Device API
"""

from __future__ import annotations

from fastapi import (
    APIRouter,
)

from open_bos_stream.stream.inputs.device_manager import (
    DeviceManager,
)
from open_bos_stream.auth.permissions import MANAGE
from open_bos_stream.auth.roles import need

router = APIRouter(
    dependencies=[need(("drones", MANAGE))],

    prefix="/system",

    tags=["System"],

)


@router.get(
    "/video-devices",
)
async def video_devices():

    return DeviceManager.video_devices()