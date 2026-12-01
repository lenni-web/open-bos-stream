"""
Media API
"""

from __future__ import annotations

from fastapi import APIRouter

from open_bos_stream.api.deps import Config, MediaFiles, User
from open_bos_stream.auth.media_access import visible_media
from open_bos_stream.auth.permissions import VIEW
from open_bos_stream.auth.roles import need

router = APIRouter(
    dependencies=[need(("media", VIEW))],
    prefix="/media",
    tags=["Media"],
)


@router.get("/files")
async def files(user: User, library: MediaFiles, config: Config):
    """Aufnahmen und Snapshots der Drohnen der eigenen Wehr(en)."""

    return visible_media(user, library.list(), config)
